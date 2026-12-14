"""טסטים לכלים שעובדים מול בסיס הנתונים (CLAUDE.md 6.0, 8.1, 8.2, 8.4).

בסיס נתונים קטן ומומצא נבנה לכל טסט מ-data/schema.sql. כל ערך צפוי חושב ביד מהנתונים שלמטה.

היסטוריה (דוחות שמורים): 01.11, 02.11, 03.11. אין דוח ב-04.11. תאריך הדוח בטסטים: 05.11.
  S1 יוסי כהנא     A  present, present, present             -> אתמול present, רצף שמ"פ 3
  S2 יוסי לוינסון  A  present, leaving_home, org_days       -> אתמול org_days, ימי התארגנות 1
  S3 דנה גפן       A  present, gimelim(3 ימים), gimelim     -> אתמול gimelim, 2 ימים עד כה, דווחו 3
  S4 אורי זית      A  close_shamap, shamap_closed, shamap_closed -> רצף שמ"פ 0
  S5 טל ברק        B  shamap_closed, present, present       -> רצף שמ"פ 2
  S6 נוי טלמור     B  present, home, home (+ דוח ב-07.11 שלא אמור להיחשב)
  S7 רון חדש       B  אין היסטוריה (יום ראשון לגיוס)
"""
import json
import sqlite3
from pathlib import Path

import pytest

from tools import db, db_tools

ROOT = Path(__file__).resolve().parent.parent
D = "2026-11-05"

SOLDIERS = [
    ("S1", "יוסי כהנא", None, "m", "A"),
    ("S2", "יוסי לוינסון", None, "m", "A"),
    ("S3", "דנה גפן", "דנוש", "f", "A"),
    ("S4", "אורי זית", "ג'ינג'י", "m", "A"),
    ("S5", "טל ברק", None, "m", "B"),
    ("S6", "נוי טלמור", None, "f", "B"),
    ("S7", "רון חדש", None, "m", "B"),
]
HISTORY = {
    "S1": ["present", "present", "present"],
    "S2": ["present", "leaving_home", "org_days"],
    "S3": ["present", ("gimelim", 3), "gimelim"],
    "S4": ["close_shamap", "shamap_closed", "shamap_closed"],
    "S5": ["shamap_closed", "present", "present"],
    "S6": ["present", "home", "home"],
}
HISTORY_DATES = ["2026-11-01", "2026-11-02", "2026-11-03"]
MESSAGES = [  # (unit, sent_at, text)
    ("A", "2026-11-03T10:30", "שייכת לדוח של 03.11"),
    ("A", "2026-11-05T08:15", "הודעה ראשונה"),
    ("A", "2026-11-05T11:00", "תיקון"),              # בדיוק 11:00: עוד שייכת ל-05.11
    ("A", "2026-11-05T11:30", "שייכת לדוח של 06.11"),
    ("B", "2026-11-03T11:00", "בדיוק 11:00 של יום הדוח הקודם: שייכת לדוח הקודם"),
]


@pytest.fixture
def database(tmp_path, monkeypatch):
    path = tmp_path / "test.db"
    con = sqlite3.connect(path)
    con.executescript((ROOT / "data" / "schema.sql").read_text(encoding="utf-8"))
    con.executemany("INSERT INTO units VALUES (?, ?, ?)",
                    [("A", "פלוגה א", "פלוגה"), ("B", "מחלקת קשר", "מחלקה")])
    con.executemany("INSERT INTO soldiers VALUES (?, ?, ?, ?, ?, NULL)", SOLDIERS)
    for sid, statuses in HISTORY.items():
        for day, entry in zip(HISTORY_DATES, statuses, strict=True):
            status, gim = entry if isinstance(entry, tuple) else (entry, None)
            con.execute("INSERT INTO daily_reports VALUES (?, ?, ?, ?, NULL, 'generated', ?)",
                        (day, sid, status, gim, f"{day}T11:00"))
    con.execute("INSERT INTO daily_reports VALUES ('2026-11-07', 'S6', 'home', NULL, NULL, 'generated', 'x')")
    con.executemany("INSERT INTO messages (report_date, unit_id, sender, sent_at, text) VALUES (?, ?, 'מפקד', ?, ?)",
                    [(sent[:10], unit, sent, text) for unit, sent, text in MESSAGES])
    con.commit()
    con.close()
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{path}")
    return path


def soldier(result, sid):
    return next(s for s in result["soldiers"] if s["soldier_id"] == sid)


def stored(path, report_date):
    con = sqlite3.connect(path)
    try:
        return {r[0]: r[1:] for r in con.execute(
            "SELECT soldier_id, status, gimelim_days, source, alerts FROM daily_reports WHERE report_date = ?",
            (report_date,))}
    finally:
        con.close()


# ---------------------------------------------------------------- הרשאות
def test_write_through_read_only_connection_fails(database):
    with db.ro_connection() as con, pytest.raises(sqlite3.OperationalError):
        con.all("DELETE FROM soldiers")


def test_read_only_connection_can_read(database):
    with db.ro_connection() as con:
        assert con.value("SELECT COUNT(*) AS n FROM soldiers") == 7


def test_missing_database_returns_error(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'nope.db'}")
    assert "error" in db_tools.get_unit("A", D)


def test_postgres_without_read_only_url_refuses_instead_of_using_admin(monkeypatch):
    # בלי DATABASE_URL_RO אסור "ליפול" לחיבור הכותב: הסוכן היה מקבל הרשאת כתיבה
    monkeypatch.setenv("DATABASE_URL", "postgresql://admin@example/db")
    monkeypatch.delenv("DATABASE_URL_RO", raising=False)
    assert "DATABASE_URL_RO" in db_tools.get_unit("A", D)["error"]


@pytest.mark.parametrize("sql, expected", [
    ("SELECT * FROM t WHERE a = :a AND b = :b_2", "SELECT * FROM t WHERE a = %(a)s AND b = %(b_2)s"),
    ("SELECT CAST(:u AS TEXT)", "SELECT CAST(%(u)s AS TEXT)"),
    ("SELECT x::text FROM t", "SELECT x::text FROM t"),            # המרת טיפוס של Postgres לא נוגעים
    ("SELECT '5%' FROM t WHERE a = :a", "SELECT '5%%' FROM t WHERE a = %(a)s"),
])
def test_named_params_converted_for_postgres(sql, expected):
    assert db.to_pyformat(sql) == expected


def test_unsupported_database_url_returns_error(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "mysql://somewhere/db")
    assert "error" in db_tools.lookup_soldier("דנה")


# ---------------------------------------------------------------- get_unit
def test_get_unit_previous_report_is_last_saved_not_calendar_yesterday(database):
    assert db_tools.get_unit("A", D)["previous_report_date"] == "2026-11-03"


def test_get_unit_messages_by_send_time_window(database):
    res = db_tools.get_unit("A", D)
    assert res["reported_today"] is True
    assert [(m["message_order"], m["text"]) for m in res["messages"]] == [(1, "הודעה ראשונה"), (2, "תיקון")]


def test_get_unit_message_exactly_at_previous_cutoff_belongs_to_previous_report(database):
    res = db_tools.get_unit("B", D)
    assert res["reported_today"] is False
    assert res["messages"] == []


def test_get_unit_unit_details_and_soldier_list(database):
    res = db_tools.get_unit("A", D)
    assert res["unit"] == {"unit_id": "A", "name": "פלוגה א", "unit_type": "פלוגה"}
    assert [s["soldier_id"] for s in res["soldiers"]] == ["S1", "S2", "S3", "S4"]
    assert soldier(res, "S3")["nicknames"] == "דנוש"


@pytest.mark.parametrize("sid, expected", [
    ("S1", {"yesterday_status": "present", "shamap_streak": 3, "org_days_used": 0, "org_days_entitled": 0,
            "gimelim_days_reported": None, "gimelim_days_so_far": 0}),
    ("S2", {"yesterday_status": "org_days", "shamap_streak": 3, "org_days_used": 1, "org_days_entitled": 0,
            "gimelim_days_reported": None, "gimelim_days_so_far": 0}),
    # ימי גימלים שדווחו: נשמרו ביום הראשון בלבד, ועדיין נלקחים מאותו רצף
    ("S3", {"yesterday_status": "gimelim", "shamap_streak": 3, "org_days_used": 0, "org_days_entitled": 0,
            "gimelim_days_reported": 3, "gimelim_days_so_far": 2}),
    ("S4", {"yesterday_status": "shamap_closed", "shamap_streak": 0, "org_days_used": 0, "org_days_entitled": 0,
            "gimelim_days_reported": None, "gimelim_days_so_far": 0}),
])
def test_get_unit_history_fields(database, sid, expected):
    got = soldier(db_tools.get_unit("A", D), sid)
    assert {k: got[k] for k in expected} == expected


def test_get_unit_streak_restarts_after_shamap_closed(database):
    assert soldier(db_tools.get_unit("B", D), "S5")["shamap_streak"] == 2


def test_get_unit_ignores_reports_after_report_date(database):
    assert soldier(db_tools.get_unit("B", D), "S6")["yesterday_status"] == "home"


def test_get_unit_report_already_saved_today_is_not_yesterday(database):
    # שמירה חוזרת של אותו יום: "אתמול" הוא עדיין 03.11, לא הדוח של היום עצמו
    db_tools.save_daily_report(D, [r("S1", "leaving_home")])
    res = db_tools.get_unit("A", D)
    assert res["previous_report_date"] == "2026-11-03"
    assert soldier(res, "S1")["yesterday_status"] == "present"


def test_get_unit_will_report_breaks_shamap_streak(database):
    con = sqlite3.connect(database)
    con.executemany("INSERT INTO daily_reports VALUES (?, 'S7', ?, NULL, NULL, 'generated', 'x')",
                    [("2026-11-02", "will_report"), ("2026-11-03", "present")])
    con.commit()
    con.close()
    assert soldier(db_tools.get_unit("B", D), "S7")["shamap_streak"] == 1


def test_get_unit_message_after_cutoff_excluded_even_when_alone(database):
    con = sqlite3.connect(database)
    con.execute("INSERT INTO messages (report_date, unit_id, sender, sent_at, text) "
                "VALUES ('2026-11-05', 'B', 'מפקד', '2026-11-05T11:01', 'מאוחר מדי')")
    con.commit()
    con.close()
    assert db_tools.get_unit("B", D)["reported_today"] is False


def test_get_unit_soldier_without_history(database):
    s7 = soldier(db_tools.get_unit("B", D), "S7")
    assert s7["yesterday_status"] is None
    assert s7["shamap_streak"] == 0


def test_get_unit_entitlement_boundary_at_seven_days(database):
    con = sqlite3.connect(database)
    for day in ("2026-11-04", "2026-11-05", "2026-11-06", "2026-11-07"):   # S1: 3 + 4 = 7 ימים ברצף
        con.execute("INSERT INTO daily_reports VALUES (?, 'S1', 'present', NULL, NULL, 'generated', 'x')", (day,))
    con.commit()
    con.close()
    s1 = soldier(db_tools.get_unit("A", "2026-11-08"), "S1")
    assert (s1["shamap_streak"], s1["org_days_entitled"]) == (7, 1)


def test_get_unit_first_report_ever(database):
    res = db_tools.get_unit("A", "2026-10-01")
    assert res["previous_report_date"] is None
    assert soldier(res, "S1")["yesterday_status"] is None


def test_get_unit_accepts_unit_name_as_written_in_message(database):
    res = db_tools.get_unit("מחלקת קשר", D)
    assert res["unit"]["unit_id"] == "B"
    assert [s["soldier_id"] for s in res["soldiers"]] == ["S5", "S6", "S7"]


def test_get_unit_unknown_unit_lists_existing_units(database):
    err = db_tools.get_unit("פלוגה ג", D)["error"]
    assert "A (פלוגה א)" in err and "B (מחלקת קשר)" in err


def test_build_report_accepts_all_others_as_list(database):
    con = sqlite3.connect(database)
    con.execute("INSERT INTO messages (report_date, unit_id, sender, sent_at, text) "
                "VALUES ('2026-11-05', 'B', 'מפקד', '2026-11-05T09:00', 'כולם פה חוץ מנוי')")
    con.commit()
    con.close()
    rep = db_tools.build_report(D, [{"soldier_id": "S6", "event": "at_home", "message_order": 1}],
                                all_others=[{"unit_id": "B", "event": "here"}])
    rows = {x["soldier_id"]: x for x in rep["rows"]}
    assert (rows["S5"]["status"], rows["S5"]["source"]) == ("present", "all_others")
    assert rows["S6"]["status"] == "home"
    assert rows["S7"]["status"] == "present"     # יום ראשון לגיוס + פה = נוכח


@pytest.mark.parametrize("unit_id, report_date", [("Z", D), ("A", "5/11/2026"), ("A", "2026-13-01"), ("", D)])
def test_get_unit_invalid_input(database, unit_id, report_date):
    assert "error" in db_tools.get_unit(unit_id, report_date)


# ---------------------------------------------------------------- lookup_soldier
@pytest.mark.parametrize("name, sid", [
    ("דנה", "S3"),               # שם פרטי
    ("  דנה   גפן ", "S3"),       # שם מלא עם רווחים מיותרים
    ("גפן", "S3"),               # שם משפחה
    ("דנוש", "S3"),              # כינוי
    ("ג׳ינג׳י", "S4"),           # כינוי עם גרש עברי במקום גרש רגיל
    ("כהנא", "S1"),
    ("טל", "S5"),                # לא "נוי טלמור": משווים מילים שלמות, לא חלקי מילה
])
def test_lookup_single_match(database, name, sid):
    assert db_tools.lookup_soldier(name)["match"]["soldier_id"] == sid


def test_lookup_ambiguous_returns_candidates_without_guessing(database):
    res = db_tools.lookup_soldier("יוסי", "A")
    assert "match" not in res
    assert [c["soldier_id"] for c in res["candidates"]] == ["S1", "S2"]


def test_lookup_filters_by_unit(database):
    assert "error" in db_tools.lookup_soldier("דנה", "B")


def test_lookup_match_contains_unit(database):
    assert db_tools.lookup_soldier("טל")["match"] == {"soldier_id": "S5", "full_name": "טל ברק", "unit_id": "B"}


@pytest.mark.parametrize("name, unit_id", [("גדעון", None), ("", None), ("   ", None), ("דנה", "Z")])
def test_lookup_errors(database, name, unit_id):
    assert "error" in db_tools.lookup_soldier(name, unit_id)


# ---------------------------------------------------------------- save_daily_report
def r(sid, status, **kw):
    return {"soldier_id": sid, "status": status, **kw}


def test_save_valid_report(database):
    res = db_tools.save_daily_report(D, [r("S1", "present"), r("S7", "present")])
    assert res == {"saved": 2, "date": D}
    rows = stored(database, D)
    assert rows["S1"][:3] == ("present", None, "saved")
    assert set(rows) == {"S1", "S7"}


def test_saved_report_becomes_yesterday(database):
    db_tools.save_daily_report(D, [r("S1", "leaving_home")])
    assert soldier(db_tools.get_unit("A", "2026-11-06"), "S1")["yesterday_status"] == "leaving_home"


def test_save_rejects_invalid_transition_and_writes_nothing(database):
    res = db_tools.save_daily_report(D, [r("S1", "present"), r("S4", "home")])   # שמ"פ סגור -> בבית
    assert "error" in res
    assert stored(database, D) == {}


def test_save_force_writes_invalid_transition_with_alert(database):
    res = db_tools.save_daily_report(D, [r("S4", "home")], force=True)
    assert res["saved"] == 1
    assert json.loads(stored(database, D)["S4"][3]) == ["invalid_transition"]


def test_save_first_day_rule_applies(database):
    assert "error" in db_tools.save_daily_report(D, [r("S7", "home")])   # יום ראשון: רק present / will_report


def test_save_carries_gimelim_days_forward(database):
    db_tools.save_daily_report(D, [r("S3", "gimelim")])
    assert stored(database, D)["S3"][1] == 3


def test_save_twice_updates_instead_of_duplicating(database):
    db_tools.save_daily_report(D, [r("S1", "present")])
    db_tools.save_daily_report(D, [r("S1", "leaving_home")])
    assert stored(database, D)["S1"][0] == "leaving_home"


@pytest.mark.parametrize("rows", [
    [],
    [r("S1", None)],                 # חסר דיווח: אי אפשר לשמור, גם לא עם force
    [r("S1", "sleeping")],           # סטטוס לא קיים
    [r("S99", "present")],           # חייל לא קיים
    [r("S1", "present"), r("S1", "home")],   # אותו חייל פעמיים
    [r("S3", "gimelim", gimelim_days=0)],
])
def test_save_invalid_rows_with_force_still_rejected(database, rows):
    assert "error" in db_tools.save_daily_report(D, rows, force=True)
    assert stored(database, D) == {}


def test_save_invalid_date(database):
    assert "error" in db_tools.save_daily_report("05/11", [r("S1", "present")])


# ---------------------------------------------------------------- build_report מול בסיס הנתונים
def test_build_report_reads_history_and_messages(database):
    rep = db_tools.build_report(D, [{"soldier_id": "S1", "event": "here", "message_order": 1}])
    codes = [(a["code"], a.get("soldier_id") or a.get("unit_id")) for a in rep["alerts"]]
    assert ("report_gap", None) in codes                  # הדוח הקודם מ-03.11
    assert ("unit_not_reported", "B") in codes            # ל-B אין הודעה בחלון
    assert ("soldier_missing", "S2") in codes             # A דיווחה, S2 לא הוזכר
    assert ("soldier_missing", "S7") not in codes         # B לא דיווחה: לא מתריעים על כל חייל
    rows = {x["soldier_id"]: x for x in rep["rows"]}
    assert rows["S1"]["status"] == "present"
    assert rows["S7"]["source"] == "missing"


def test_build_report_uses_saved_gimelim_count(database):
    # S3 בגימלים 2 ימים מתוך 3: היום השלישי עוד בתוקף, בלי gimelim_exceeded
    rep = db_tools.build_report(D, [{"soldier_id": "S3", "event": "gimelim", "message_order": 1}])
    assert [a["code"] for a in rep["alerts"] if a.get("soldier_id") == "S3"] == []


def test_build_report_invalid_date(database):
    assert "error" in db_tools.build_report("yesterday", [])


def test_list_units(database):
    assert db_tools.list_units() == {"units": [{"unit_id": "A", "name": "פלוגה א"},
                                               {"unit_id": "B", "name": "מחלקת קשר"}]}


def test_list_report_dates(database):
    assert db_tools.list_report_dates() == {"dates": ["2026-11-03", "2026-11-05"]}


# ---------------------------------------------------------------- כתובת Postgres
GOOD = "postgresql://agent_ro.abcref:s3cr%40t@aws-1-ap-southeast-1.pooler.supabase.com:5432/postgres"


def test_postgres_params_split_and_decode():
    assert db.postgres_params(GOOD, "X") == {
        "host": "aws-1-ap-southeast-1.pooler.supabase.com", "port": 5432, "user": "agent_ro.abcref",
        "password": "s3cr@t", "dbname": "postgres", "sslmode": "require"}


def test_postgres_params_tolerates_spaces_and_quotes():
    assert db.postgres_params(f'  "{GOOD}"\n', "X")["host"] == "aws-1-ap-southeast-1.pooler.supabase.com"


@pytest.mark.parametrize("bad, part", [
    ("postgresql://agent_ro.abcref:pw@/postgres", "שם השרת"),
    ("postgresql://agent_ro.abcref:pw@aws..supabase.com:5432/postgres", "שם השרת"),
    ("postgresql://agent_ro.abcref@aws-1.pooler.supabase.com:5432/postgres", "סיסמה"),
    ("https://aws-1.pooler.supabase.com", "postgresql"),
])
def test_postgres_params_explains_what_is_wrong_without_password(bad, part):
    with pytest.raises(db.DatabaseUnavailable) as err:
        db.postgres_params(bad, "DATABASE_URL_RO")
    assert part in str(err.value) and "DATABASE_URL_RO" in str(err.value)
    assert "pw" not in str(err.value)


# ---- add_soldier: חייל שהגיע באמצע הסבב (רק מהטופס בממשק) ----
def test_add_soldier_gets_next_id_and_is_found(database):
    out = db_tools.add_soldier("  דנה   שקד ", "B", "f", nicknames="שקדי, ", role="קשרית")
    sid = out["added"]["soldier_id"]
    assert out["added"]["full_name"] == "דנה שקד"
    assert db_tools.lookup_soldier("שקדי")["match"]["soldier_id"] == sid
    assert sid in {s["soldier_id"] for s in db_tools.get_unit("B", "2026-11-07")["soldiers"]}


def test_add_soldier_refuses_bad_input_and_duplicates(database):
    assert "error" in db_tools.add_soldier("דנה", "B", "f")             # בלי שם משפחה
    assert "error" in db_tools.add_soldier("דנה שקד", "Z", "f")         # מסגרת לא קיימת
    assert "error" in db_tools.add_soldier("דנה שקד", "B", "x")
    db_tools.add_soldier("דנה שקד", "B", "f")
    assert "error" in db_tools.add_soldier("דנה שקד", "B", "f")


def test_agent_cannot_add_soldiers():
    from tools import registry
    assert "add_soldier" not in registry.RUNNABLE
    assert "add_soldier" not in {t["function"]["name"] for t in registry.TOOL_SCHEMAS}
