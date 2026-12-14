"""
הגדרות הכלים שנשלחות למודל (JSON schema בפורמט OpenAI), ואילו מהם הלולאה רשאית להריץ.

- למודל יש בדיוק 4 כלים, ואין כלי SQL חופשי (מרחב פעולה מצומצם, CLAUDE.md 9. ההנחיות: 2-4 כלים).
- שינוי סטטוס לבקשת השלישה עובר דרך save_daily_report: זו רק הצעה, שנכנסת לטבלה שעל המסך עד "אשר".
- save_daily_report מוגדר למודל כדי שיוכל להציע שמירה, אבל הוא לא ב-RUNNABLE:
  הלולאה עוצרת ומחכה ל"אשר" בממשק (8.4). גם force לא מוגדר כאן, כי הוא מגיע רק מכפתור בממשק.
"""

from __future__ import annotations

from tools import db_tools, rules

DATE = {"type": "string", "description": "תאריך הדוח בפורמט YYYY-MM-DD"}

TOOL_SCHEMAS: list[dict] = [
    {"type": "function", "function": {
        "name": "get_unit",
        "description": "מחזיר את חיילי המסגרת עם הסטטוס שלהם בדוח הקודם, ואת ההודעות של המפקד לתאריך הדוח. "
                       "לקרוא פעם אחת לכל מסגרת.",
        "parameters": {"type": "object", "properties": {
            "unit_id": {"type": "string", "description": "מזהה המסגרת (U1) או השם שלה כפי שכתוב בהודעה"},
            "report_date": DATE,
        }, "required": ["unit_id", "report_date"]}}},
    {"type": "function", "function": {
        "name": "lookup_soldier",
        "description": "מחפש חייל לפי שם פרטי, שם משפחה, שם מלא או כינוי. אם חוזרים כמה מועמדים, "
                       "לשאול את המשתמשת ולא לבחור.",
        "parameters": {"type": "object", "properties": {
            "name": {"type": "string", "description": "השם כפי שנכתב בהודעה"},
            "unit_id": {"type": "string", "description": "מזהה המסגרת, אם ידוע"},
        }, "required": ["name"]}}},
    {"type": "function", "function": {
        "name": "build_report",
        "description": "בונה את דוח 1 המלא מהאזכורים: גוזר סטטוסים, משלים חיילים שלא הוזכרו ומחשב התראות. "
                       "לקרוא פעם אחת בסוף, עם כל האזכורים מכל המסגרות.",
        "parameters": {"type": "object", "properties": {
            "report_date": DATE,
            "mentions": {"type": "array", "description": "כל חייל שהוזכר בהודעות", "items": {
                "type": "object", "properties": {
                    "soldier_id": {"type": "string"},
                    "event": {"type": "string", "enum": sorted(rules.EVENTS),
                              "description": "מה המפקד דיווח, מתוך הרשימה בלבד. לא סטטוס"},
                    "message_order": {"type": "integer", "description": "message_order של ההודעה מ-get_unit"},
                    "gimelim_days": {"type": "integer", "description": "מספר ימי גימלים, רק אם נכתב"},
                }, "required": ["soldier_id", "event", "message_order"]}},
            "all_others": {"type": "array", "description": "מסגרות שבהן נכתב 'כולם פה חוץ מ...'", "items": {
                "type": "object", "properties": {
                    "unit_id": {"type": "string"},
                    "event": {"type": "string", "enum": ["here"]},
                }, "required": ["unit_id", "event"]}},
            "unknown_names": {"type": "array", "description": "שמות שלא נמצאו ב-lookup_soldier", "items": {
                "type": "object", "properties": {
                    "name": {"type": "string"},
                    "unit_id": {"type": "string"},
                }, "required": ["name", "unit_id"]}},
        }, "required": ["report_date", "mentions"]}}},
    {"type": "function", "function": {
        "name": "save_daily_report",
        "description": "מציע לשמור את הדוח, או לשנות סטטוס של חייל כשהמשתמשת מבקשת. השמירה לא מתבצעת מיד: "
                       "השורות נכנסות לטבלה שעל המסך, והמשתמשת מאשרת בממשק.",
        "parameters": {"type": "object", "properties": {
            "report_date": DATE,
            "rows": {"type": "array", "items": {
                "type": "object", "properties": {
                    "soldier_id": {"type": "string"},
                    "status": {"type": "string", "enum": sorted(rules.STATUSES)},
                    "gimelim_days": {"type": "integer"},
                }, "required": ["soldier_id", "status"]}},
        }, "required": ["report_date", "rows"]}}},
]

SCHEMA_BY_NAME = {t["function"]["name"]: t["function"]["parameters"] for t in TOOL_SCHEMAS}

# מה שהלולאה רשאית להריץ בעצמה. כולם קוראים דרך החיבור לקריאה בלבד.
RUNNABLE = {
    "get_unit": db_tools.get_unit,
    "lookup_soldier": db_tools.lookup_soldier,
    "build_report": db_tools.build_report,
}

SAVE_TOOL = "save_daily_report"
