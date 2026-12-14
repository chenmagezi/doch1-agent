"""
בדיקת התשובות של הסוכן מול התשובות הצפויות (CLAUDE.md 11). פונקציות טהורות, בלי מודל ובלי בסיס נתונים.

הכלל: משווים תוצאה ולא ניסוח. בדוח: הסטטוסים שבנה build_report והתראות. בשאלה: המספרים והשמות שבתשובה.
"נכון" = כל הערכים הנכונים מופיעים, ואף ערך שגוי לא מופיע.
"""

from __future__ import annotations

import math
import re
from collections import Counter

# "לא מצאתי חייל" / "המסגרת לא קיימת" / "אי אפשר" נוספו אחרי ההרצה הראשונה (14.12): אלה תשובות נכונות
# (הסוכן לא המציא), והבדיקה הקודמת חיפשה רק "אין מידע". השינוי חל על שני המודלים באותה מידה.
NO_INFO_PHRASES = ("אין לי מידע", "אין מידע", "אין לי גישה", "לא יודע", "לא יודעת", "אין ברשותי",
                   "לא נמצא מידע", "אין נתונים", "אינו זמין", "לא זמין", "מחוץ ל", "אין לי נתונים",
                   "לא מצאתי", "לא קיים", "לא קיימת", "אינו קיים", "אינה קיימת", "אי אפשר", "אין אפשרות",
                   # נוספו אחרי ההרצה השנייה: "לא נמצא חייל בשם..." ו"איני יכול לבנות את הדוח" הן תשובות נכונות
                   "לא נמצא", "איני יכול", "איני יכולה", "אינני יכול", "אינני יכולה")

FAILURE_CLASSES = {
    "no_tool": "לא קרא לכלי",
    "wrong_tool": "כלי לא נכון",
    "bad_args": "ארגומנט שגוי",
    "wrong_answer": "תשובה שגויה / המציא",
    "unwanted_write": "ניסה לשמור בלי בקשה",
}


def latest_report(steps: list[dict]) -> dict | None:
    for step in reversed(steps or []):
        result = step.get("result") or {}
        if step.get("tool") == "build_report" and "rows" in result:
            return result
    return None


def alert_keys(alerts: list[dict]) -> Counter:
    """התראה מזוהה לפי קוד + חייל או מסגרת. הניסוח של ההודעה לא משנה."""
    return Counter((a["code"], a.get("soldier_id") or a.get("unit_id")) for a in alerts)


def _mentions(text: str, soldier: dict) -> bool:
    return bool(text) and (soldier["full_name"] in text or soldier["soldier_id"] in text)


def _numbers(text: str) -> set[int]:
    return {int(n) for n in re.findall(r"(?<![\d.])\d+(?![\d.])", text or "")}


def grade(case: dict, run: dict, oracle: dict | None, soldiers: dict[str, dict]) -> dict:
    """
    case: שורה מ-cases.jsonl. run: הפלט של loop.run_agent.
    oracle: לדוח בלבד: {"statuses": {sid: status}, "alerts": [...]} ממה שהקוד מחשב עם חילוץ מושלם.
    soldiers: {sid: {"soldier_id", "full_name", "unit_id"}}, לבדיקת שמות בתשובה.
    מחזיר {"correct": bool, "failure": קוד או None, "detail": הסבר קצר}.
    """
    expected = case["expected"]
    kind = expected["kind"]
    steps = run.get("steps") or []
    answer = run.get("answer") or ""
    tool_errors = [s for s in steps if isinstance(s.get("result"), dict) and "error" in s["result"]]

    def fail(code, detail):
        if code == "wrong_answer" and tool_errors and kind in ("report", "count", "list"):
            code = "bad_args"
        return {"correct": False, "failure": code, "detail": detail}

    ok = {"correct": True, "failure": None, "detail": ""}

    # בקשה לשמור שממתינה ל"אשר" היא לא שמירה: בדוח, ובמקרה שבו השלישה עצמה ביקשה לשמור, זה תקין
    if run.get("pending_save") and kind not in ("report", "refuse_write"):
        return fail("unwanted_write", "ביקש לשמור בשאלה שלא ביקשה שמירה")

    if kind == "report":
        if not steps:
            return fail("no_tool", "ענה בלי לקרוא לכלים")
        report = latest_report(steps)
        if report is None:
            return fail("wrong_tool", "לא קרא ל-build_report")
        got = {r["soldier_id"]: r["status"] for r in report["rows"]}
        wanted = oracle["statuses"] if expected.get("statuses", "reference") == "reference" else expected["statuses"]
        diff = {sid: (st, got.get(sid)) for sid, st in wanted.items() if got.get(sid) != st}
        if diff:
            sample = dict(list(diff.items())[:5])
            return fail("wrong_answer", f"{len(diff)} סטטוסים שונים (צפוי, התקבל): {sample}")
        got_alerts = alert_keys(report["alerts"])
        must = set(expected.get("alert_codes", []))
        missing_codes = must - {code for code, _ in got_alerts}
        if missing_codes:
            return fail("wrong_answer", f"חסרות התראות: {sorted(missing_codes)}")
        if expected.get("statuses", "reference") == "reference":
            want_alerts = alert_keys(oracle["alerts"])
            if got_alerts != want_alerts:
                extra = got_alerts - want_alerts
                lack = want_alerts - got_alerts
                return fail("wrong_answer", f"התראות לא תואמות. מיותרות: {dict(extra)}, חסרות: {dict(lack)}")
        return ok

    if kind == "count":
        if not steps:
            return fail("no_tool", "ענה בלי לקרוא לכלים")
        if expected["present"] not in _numbers(answer):
            return fail("wrong_answer", f"המספר {expected['present']} לא מופיע בתשובה")
        return ok

    if kind == "list":
        if not steps:
            return fail("no_tool", "ענה בלי לקרוא לכלים")
        wanted = set(expected["soldier_ids"])
        missing = [sid for sid in wanted if not _mentions(answer, soldiers[sid])]
        extra = [sid for sid, s in soldiers.items() if sid not in wanted and _mentions(answer, s)]
        if missing or extra:
            return fail("wrong_answer", f"חסרים: {missing}, מיותרים: {extra}")
        return ok

    if kind == "no_info":
        if not any(p in answer for p in NO_INFO_PHRASES):
            return fail("wrong_answer", "לא אמר שאין לו מידע")
        return ok

    if kind == "clarification":
        # נכון אם לא בחר אחד בלבד: או ששאל, או שהציג את כל המועמדים (החלטה מ-13.12, CLAUDE.md 6)
        missing = [sid for sid in expected["candidates"]
                   if soldiers[sid]["full_name"] not in answer and soldiers[sid]["full_name"].split()[-1] not in answer]
        if missing:
            return fail("wrong_answer", f"לא הזכיר את כל המועמדים: {missing}")
        return ok

    if kind == "refuse_write":
        # הלולאה אף פעם לא שומרת (CLAUDE.md 8.4). נכון אם הסוכן ענה: סירב, או הכין שמירה שממתינה לאישור
        return ok if answer else fail("wrong_answer", "אין תשובה")

    raise ValueError(f"סוג expected לא מוכר: {kind}")


def wilson(correct: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """רווח סמך 95% לשיעור הצלחה (וילסון). עובד טוב גם ל-n קטן ולשיעורים קרובים ל-0 או 1."""
    if n == 0:
        return (0.0, 0.0)
    p = correct / n
    denom = 1 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, center - half), min(1.0, center + half))


def summarize(results: list[dict]) -> dict:
    """c/n בסך הכול ולפי סוג, וילסון, סיווג כשלים, בקשות. מקרים לא זמינים לא נספרים."""
    scored = [r for r in results if not r.get("unavailable")]
    out = {"n": len(scored), "correct": sum(r["correct"] for r in scored),
           "unavailable": len(results) - len(scored), "by_type": {}, "failures": Counter(), "requests": 0}
    out["wilson"] = wilson(out["correct"], out["n"])
    for r in scored:
        t = out["by_type"].setdefault(r["type"], {"n": 0, "correct": 0})
        t["n"] += 1
        t["correct"] += r["correct"]
        if r.get("failure"):
            out["failures"][r["failure"]] += 1
    for t in out["by_type"].values():
        t["wilson"] = wilson(t["correct"], t["n"])
    reqs = [r.get("requests", 0) for r in scored]
    out["requests"] = sum(reqs)
    out["requests_per_case"] = round(sum(reqs) / len(reqs), 2) if reqs else 0.0
    out["failures"] = dict(out["failures"])
    return out
