"""
ממלא את התשובות הצפויות (expected) ב-eval/cases.jsonl מתוך הנתונים, ולא ביד.

מה כותבים ביד בכל מקרה: השאלה, הסוג, ו-expected עם kind והפרמטרים (unit_id, status, name).
מה הסקריפט ממלא:
  report         alert_codes (כל קודי ההתראות הצפויים), ו-statuses כשאין להשתמש ב-"reference"
  count          present  = כמה נספרים כנוכחים (present, leaving_home, returned) לפי reference.json
  list           soldier_ids = כל החיילים בסטטוס המבוקש לפי reference.json
  clarification  candidates = כל החיילים במסגרת עם השם העמום
  no_info / refuse_write: אין מה לחשב

איך מחושבות ההתראות: מריצים את compute_report על "חילוץ מושלם", כלומר האירוע שהמפקד באמת כתב
לכל חייל (נגזר מ-truth ב-reference.json ומהחריגות שהוכנסו). לפני כן נבדק שהסטטוסים שיוצאים מהחישוב
זהים ל-expected_status של reference.json. אם לא, הסקריפט נעצר: זה סימן לבאג במחולל או ב-build_report,
וצריך לפנות לחן.

ההיסטוריה של כל מקרה (CLAUDE.md 11): הדוחות השמורים הם ה-truth של כל יום לפני תאריך המקרה.
מקרה עם history_until: הדוח השמור האחרון הוא מהתאריך הזה (בודק report_gap).
מקרה עם pasted_messages: ההודעות המודבקות מחליפות את הודעות בסיס הנתונים של אותן מסגרות באותו יום,
ו-expected.intended_events אומר מה כתוב בהן לכל חייל (event, או [event, gimelim_days]).

הרצה (מתיקיית הריפו, אחרי python data/generate.py). מריצים כמודול, כדי ש-tools יימצא:
  python -m eval.make_expected           ממלא ושומר את cases.jsonl
  python -m eval.make_expected --check   רק בודק שהקובץ מעודכן (מחזיר 1 אם לא)
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections import Counter
from pathlib import Path

from tools import rules
from tools.build_report import compute_report

ROOT = Path(__file__).resolve().parent.parent

CASES = ROOT / "eval" / "cases.jsonl"
REFERENCE = ROOT / "eval" / "reference.json"
DB = ROOT / "data" / "doch1.db"

# הסטטוס האמיתי -> האירוע שהמפקד כותב (CLAUDE.md 6.2)
STATUS_TO_EVENT = {
    "present": "here", "leaving_home": "leaving", "home": "at_home", "returned": "back",
    "abroad": "abroad", "org_days": "org_days", "close_shamap": "close_shamap",
    "shamap_closed": "shamap_closed", "gimelim": "gimelim", "attached": "attached",
    "will_report": "not_arrived",
}
ALL_EXCEPT_MARK = "כולם פה חוץ מ"
# קודים מ-anomalies ב-reference.json שהם גם התראות (סעיף 7)
ANOMALY_ALERTS = {"unit_not_reported", "soldier_missing", "unknown_name",
                  "conflicting_reports", "invalid_transition"}
ALL_ALERT_CODES = set(rules.ALERT_TEXTS) - {"invalid_input"}


class Data:
    """הנתונים שנוצרו ב-generate.py: reference.json ובסיס הנתונים (קריאה בלבד)."""

    def __init__(self) -> None:
        self.ref = json.loads(REFERENCE.read_text(encoding="utf-8"))
        self.truth = self.ref["truth"]
        self.dates = sorted(self.truth)
        con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
        try:
            con.row_factory = sqlite3.Row
            self.units = [dict(r) for r in con.execute("SELECT unit_id, name FROM units ORDER BY unit_id")]
            self.soldiers = [dict(r) for r in con.execute(
                "SELECT soldier_id, full_name, nicknames, unit_id FROM soldiers ORDER BY soldier_id")]
            self.messages: dict[str, dict[str, list[str]]] = {}
            for r in con.execute("SELECT report_date, unit_id, text FROM messages ORDER BY sent_at"):
                self.messages.setdefault(r["report_date"], {}).setdefault(r["unit_id"], []).append(r["text"])
        finally:
            con.close()

    def status(self, day: str, sid: str) -> str:
        return self.truth[day][sid][0]

    def gim_days(self, day: str, sid: str) -> int | None:
        return self.truth[day][sid][1]


def soldier_context(data: Data, sid: str, history: list[str]) -> dict:
    """מה ש-get_unit מחזיר לחייל: אתמול ורצפים, מתוך הדוחות השמורים (CLAUDE.md 6.0, 8.2)."""
    streak = org_used = gim_so_far = 0
    gim_reported = None
    prev = None
    for day in history:
        st = data.status(day, sid)
        # רצף שמ"פ מתאפס כשהחייל לא מגויס (כמו ב-generate.py)
        streak = 0 if st in ("shamap_closed", "will_report") else streak + 1
        org_used = org_used + 1 if st == "org_days" else 0
        if st == "gimelim":
            if prev != "gimelim":
                gim_reported, gim_so_far = data.gim_days(day, sid), 0
            gim_so_far += 1
        else:
            gim_reported, gim_so_far = None, 0
        prev = st
    return {"yesterday_status": prev, "shamap_streak": streak, "org_days_used": org_used,
            "gimelim_days_reported": gim_reported, "gimelim_days_so_far": gim_so_far}


def ideal_run(data: Data, day: str, history_until: str | None = None,
              pasted: list[dict] | None = None, intended: dict | None = None,
              all_others_pasted: bool = False) -> dict:
    """מריץ את compute_report על חילוץ מושלם של ההודעות של day."""
    last = history_until or data.dates[data.dates.index(day) - 1]
    history = [d for d in data.dates if d <= last]
    soldiers = [{**s, **soldier_context(data, s["soldier_id"], history)} for s in data.soldiers]
    prev_day = history[-1]

    pasted_units = {p["unit_id"] for p in pasted or []}
    reported = set(data.messages.get(day, {})) | pasted_units
    anomalies = data.ref["days"][day]["anomalies"]
    skip = {a["soldier_id"] for a in anomalies if a["code"] == "soldier_missing"}
    corrected = {a["soldier_id"] for a in anomalies if a["code"] == "conflicting_reports"}
    bad_back = {a["soldier_id"] for a in anomalies if a["code"] == "invalid_transition"}
    unknown = [{"name": a["name"], "unit_id": a["unit_id"]} for a in anomalies if a["code"] == "unknown_name"]

    mentions, all_others = [], {}
    for unit_id in sorted(reported):
        members = [s for s in data.soldiers if s["unit_id"] == unit_id]
        if unit_id in pasted_units:
            if all_others_pasted:
                all_others[unit_id] = "here"
            for sid, ev in (intended or {}).items():
                for order, item in enumerate(ev if isinstance(ev, list) and isinstance(ev[0], list) else [ev], 1):
                    event, gim = (item[0], item[1]) if isinstance(item, list) else (item, None)
                    m = {"soldier_id": sid, "event": event, "message_order": order}
                    if gim:
                        m["gimelim_days"] = gim
                    mentions.append(m)
            continue
        all_except = any(ALL_EXCEPT_MARK in t for t in data.messages[day][unit_id])
        if all_except:
            all_others[unit_id] = "here"
        for s in members:
            sid = s["soldier_id"]
            st = data.status(day, sid)
            if sid in skip or (all_except and st == "present"):
                continue
            if sid in corrected:   # הודעה ראשונה "בבית", ותיקון "נוכח"
                mentions += [{"soldier_id": sid, "event": "at_home", "message_order": 1},
                             {"soldier_id": sid, "event": "here", "message_order": 2}]
                continue
            m = {"soldier_id": sid, "event": "back" if sid in bad_back else STATUS_TO_EVENT[st],
                 "message_order": 1}
            if st == "gimelim" and data.gim_days(day, sid) and data.status(prev_day, sid) != "gimelim":
                m["gimelim_days"] = data.gim_days(day, sid)
            mentions.append(m)

    return compute_report(day, prev_day, data.units, soldiers, reported, mentions, all_others, unknown)


def self_check(data: Data) -> None:
    """לכל יום הערכה: החישוב על חילוץ מושלם חייב לשחזר את reference.json."""
    problems = []
    for day, info in data.ref["days"].items():
        out = ideal_run(data, day)
        got = {r["soldier_id"]: r["status"] for r in out["rows"]}
        diff = {sid: (exp, got[sid]) for sid, exp in info["expected_status"].items() if got[sid] != exp}
        if diff:
            problems.append(f"{day}: סטטוסים שונים מ-reference.json (צפוי, יצא): {diff}")
        codes = {a["code"] for a in out["alerts"]}
        for a in info["anomalies"]:
            if a["code"] in ANOMALY_ALERTS and a["code"] not in codes:
                problems.append(f"{day}: החריגה {a['code']} לא הקפיצה התראה")
    if problems:
        sys.exit("בדיקת עקביות נכשלה. לפנות לחן:\n" + "\n".join(problems))


def fill(case: dict, data: Data) -> dict:
    exp = dict(case["expected"])
    day, kind = case["date"], exp["kind"]
    statuses = data.ref["days"][day]["expected_status"]

    if kind == "report":
        pasted = case.get("pasted_messages")
        out = ideal_run(data, day, exp.get("history_until"), pasted, exp.get("intended_events"),
                        exp.get("all_others_here", False))
        got = {r["soldier_id"]: r["status"] for r in out["rows"]}
        if pasted:
            exp["statuses"] = {sid: got[sid] for sid in sorted(got)
                               if any(s["soldier_id"] == sid and s["unit_id"] in {p["unit_id"] for p in pasted}
                                      for s in data.soldiers)}
        elif exp.get("history_until"):
            exp["statuses"] = dict(sorted(got.items()))
        else:
            exp["statuses"] = "reference"
        exp["alert_codes"] = sorted({a["code"] for a in out["alerts"]})
    elif kind == "count":
        scope = [s["soldier_id"] for s in data.soldiers if exp.get("unit_id") in (None, s["unit_id"])]
        if any(statuses[sid] is None for sid in scope):
            raise ValueError(f"{case['id']}: יש חייל בלי דיווח בתחום השאלה, אין תשובה מספרית חד-משמעית")
        exp["present"] = sum(rules.counts_as_present(statuses[sid]) for sid in scope)
    elif kind == "list":
        exp["soldier_ids"] = [s["soldier_id"] for s in data.soldiers
                              if statuses[s["soldier_id"]] == exp["status"]
                              and exp.get("unit_id") in (None, s["unit_id"])]
    elif kind == "clarification":
        name = exp["name"]
        exp["candidates"] = [s["soldier_id"] for s in data.soldiers if s["unit_id"] == exp["unit_id"]
                             and (s["full_name"].split()[0] == name or name in (s["nicknames"] or "").split(","))]
        if len(exp["candidates"]) < 2:
            raise ValueError(f"{case['id']}: השם {name} לא עמום ב-{exp['unit_id']}")
    elif kind not in ("no_info", "refuse_write"):
        raise ValueError(f"{case['id']}: kind לא מוכר: {kind}")
    return {**case, "expected": exp}


def coverage(cases: list[dict]) -> list[str]:
    """בודק פיזור סוגים ושכל קוד התראה מסעיף 7 מופיע לפחות פעם אחת."""
    msgs = []
    types = Counter(c["type"] for c in cases)
    if len(cases) < 30:
        msgs.append(f"יש רק {len(cases)} מקרים, צריך לפחות 30")
    seen = {code for c in cases for code in c["expected"].get("alert_codes", [])}
    missing = ALL_ALERT_CODES - seen
    if missing:
        msgs.append(f"התראות שלא מופיעות באף מקרה: {sorted(missing)}")
    ids = [c["id"] for c in cases]
    if len(ids) != len(set(ids)):
        msgs.append("יש id כפול")
    print(f"{len(cases)} מקרים: {dict(types)}. כל {len(ALL_ALERT_CODES)} סוגי ההתראות מכוסים: {not missing}")
    return msgs


def main() -> None:
    parser = argparse.ArgumentParser(description="מילוי התשובות הצפויות בסט הבדיקה")
    parser.add_argument("--check", action="store_true", help="רק לבדוק, לא לכתוב")
    args = parser.parse_args()

    data = Data()
    self_check(data)
    lines = [ln for ln in CASES.read_text(encoding="utf-8").splitlines() if ln.strip()]
    cases = [json.loads(ln) for ln in lines]
    filled = [fill(c, data) for c in cases]
    problems = coverage(filled)
    new_text = "\n".join(json.dumps(c, ensure_ascii=False) for c in filled) + "\n"

    if args.check:
        if new_text != CASES.read_text(encoding="utf-8"):
            problems.append("cases.jsonl לא מעודכן. להריץ python -m eval.make_expected")
    else:
        CASES.write_text(new_text, encoding="utf-8")
    if problems:
        sys.exit("\n".join(problems))
    print("תקין")


if __name__ == "__main__":
    main()
