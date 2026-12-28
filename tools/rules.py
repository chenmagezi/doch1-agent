"""
כללי דוח 1 כנתונים: סטטוסים, אירועים, טבלת מעברים, גזירת סטטוס וזכאות.
המקור: CLAUDE.md, סעיפים 6 ו-7. כל שינוי כאן חייב להתאים למפרט ולטסטים.
"""

from __future__ import annotations

# קוד הסטטוס -> (תווית בעברית, האם נספר כנוכח)  [6.1]
STATUSES: dict[str, tuple[str, bool]] = {
    "present":       ("נוכח", True),
    "leaving_home":  ("נוכח יוצא הביתה", True),
    "home":          ("בבית", False),
    "returned":      ("נוכח חזר מהבית", True),
    "abroad":        ('בחו"ל', False),
    "org_days":      ("ימי התארגנות", False),
    "close_shamap":  ('לסגור שמ"פ', False),
    "shamap_closed": ('שמ"פ סגור', False),
    "gimelim":       ("גימלים", False),
    "attached":      ("מסופח", False),
    "will_report":   ("יתייצב בהמשך", False),
}

MISSING_LABEL = "חסר דיווח"

# אירועים שהמודל מחלץ מההודעה  [6.2]
EVENTS: dict[str, str] = {
    "here": "פה / נוכח",
    "leaving": "יוצא הביתה",
    "at_home": "בבית",
    "back": "חזר מהבית",
    "abroad": 'בחו"ל',
    "org_days": "התארגנות",
    "close_shamap": 'לסגור שמ"פ',
    "shamap_closed": 'שמ"פ סגור',
    "gimelim": "גימלים",
    "attached": "מסופח",
    "not_arrived": "לא הגיע / יתייצב בהמשך",
}

ANY = "ANY"   # מותר אחרי כל סטטוס

# סטטוס היום -> הסטטוסים המותרים אתמול. None = אין דוח קודם (יום ראשון לגיוס)  [6.1]
ALLOWED_PREV: dict[str, set | str] = {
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

# ביום הראשון לגיוס (אין דוח קודם) רק אלה מותרים בלי התראה  [6.1]
FIRST_DAY_ALLOWED = {"present", "will_report"}

# אירוע -> {סטטוס אתמול -> סטטוס היום}. מפתח "*" = כל סטטוס קודם.  [6.3]
_PRESENT_LIKE = ("present", "returned", "will_report", None)
DERIVE: dict[str, dict] = {
    "here": {**{p: "present" for p in _PRESENT_LIKE},
             "shamap_closed": "present",
             "leaving_home": "returned", "home": "returned",
             "abroad": "returned", "gimelim": "returned"},
    "leaving": {"present": "leaving_home", "returned": "leaving_home"},
    "at_home": {"present": "leaving_home", "returned": "leaving_home",
                "leaving_home": "home", "home": "home"},
    "back": {p: "returned" for p in ("leaving_home", "home", "abroad", "gimelim")},
    "abroad": {"*": "abroad"},
    "org_days": {"*": "org_days"},
    "close_shamap": {"*": "close_shamap"},
    "shamap_closed": {"*": "shamap_closed"},
    "gimelim": {"*": "gimelim"},
    "attached": {"*": "attached"},
    "not_arrived": {"*": "will_report"},
}

# הסטטוס "כפי שדווח" כשהצירוף לא מופיע בטבלה 6.3 (ואז מוקפצת invalid_transition)
AS_REPORTED: dict[str, str] = {
    "here": "present", "leaving": "leaving_home", "at_home": "home", "back": "returned",
}


def derive_status(event: str, prev: str | None) -> tuple[str, bool]:
    """מחזיר (סטטוס היום, האם הצירוף מופיע בטבלה 6.3)."""
    table = DERIVE[event]
    if prev in table:
        return table[prev], True
    if "*" in table:
        return table["*"], True
    return AS_REPORTED[event], False


def is_allowed(prev: str | None, status: str) -> bool:
    """האם המעבר מותר לפי טבלה 6.1 (כולל הכלל ליום הראשון)."""
    if prev is None:
        return status in FIRST_DAY_ALLOWED
    allowed = ALLOWED_PREV[status]
    return allowed == ANY or prev in allowed


def org_days_entitled(shamap_streak: int) -> int:
    """זכאות לימי התארגנות לפי ימי שמ"פ ברצף. כלל סינתטי, מומצא לצורך הפרויקט.  [6.1]"""
    if shamap_streak >= 21:
        return 3
    if shamap_streak >= 14:
        return 2
    if shamap_streak >= 7:
        return 1
    return 0


def counts_as_present(status: str | None) -> bool:
    return status is not None and STATUSES[status][1]


def label(status: str | None) -> str:
    return MISSING_LABEL if status is None else STATUSES[status][0]


# טקסטים של התראות  [7]
ALERT_TEXTS: dict[str, str] = {
    "invalid_transition": "סתירה אצל {name}: אתמול {prev}, היום {status}. לברר עם המפקד",
    "unit_not_reported": "{unit} עוד לא דיווחה ({count} חיילים בלי דיווח)",
    "soldier_missing": "חסר דיווח על {name}. לברר עם המפקד",
    "conflicting_reports": '{name}: דווח "{first}" ואחר כך "{last}". נלקח האחרון',
    "report_gap": "הדוח הקודם הוא מ-{date}. לוודא שלא חסר דוח",
    "unknown_name": 'לא זוהה חייל בשם "{name}" ב-{unit}',
    # לא "לפתוח שמ"פ": לפעמים המפקד פשוט העתיק הודעה ישנה. השלישה צריכה לברר מה נכון (הערה של חן, 14.12)
    "open_shamap": 'שימי לב: ל{name} יש שמ"פ סגור, ודווח היום "נוכח". לברר עם המפקד אם חזר/ה לבסיס '
                   '(ואז לפתוח שמ"פ) או שזו טעות בהודעה',
    # חייל שנוסף באמצע הסבב ומדווח נוכח: כנראה צריך לפתוח לו שמ"פ (הערה של חן, 14.12)
    "new_soldier_present": 'שימי לב: {name} חדש/ה ביחידה ודווח/ה היום "נוכח". לבדוק אם צריך לפתוח שמ"פ',
    "close_before_flight": 'לסגור שמ"פ ל-{name} לפני הטיסה',
    "check_shamap_after_abroad": 'לוודא שהשמ"פ של {name} פתוח',
    "gimelim_new": "לבדוק עם המפקד שהגימלים של {name} נשלחו ומועברים אלייך",
    "gimelim_no_days": "לברר עד מתי הגימלים של {name}",
    "gimelim_exceeded": "{name} בגימלים יותר מ-{days} ימים",
    "check_gimelim_return": "לוודא ש-{name} לא חזר לפני סיום הגימלים",
    "org_days_exceeded": 'ימי ההתארגנות של {name} נגמרו, לסגור שמ"פ',
    "invalid_input": "קלט לא תקין: {detail}",
}
