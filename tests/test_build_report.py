"""טסטים ל-compute_report (CLAUDE.md 6.4, 6.5, 7, 8.3).
כל תוצאה צפויה חושבה ביד מהמפרט, על מסגרת קטנה ומומצאת."""
import pytest

from tools.build_report import compute_report

DATE = "2026-11-10"
PREV_DATE = "2026-11-09"
UNITS = [{"unit_id": "A", "name": "פלוגה א"}, {"unit_id": "B", "name": "מחלקת קשר"}]


def soldier(sid, unit="A", prev="present", streak=10, org_used=0, gim_days=None, gim_so_far=0):
    return {"soldier_id": sid, "full_name": f"חייל {sid}", "unit_id": unit, "yesterday_status": prev,
            "shamap_streak": streak, "org_days_used": org_used,
            "gimelim_days_reported": gim_days, "gimelim_days_so_far": gim_so_far}


def run(soldiers, mentions, reported=("A",), all_others=None, unknown=None, prev_date=PREV_DATE):
    # רק המסגרות שיש בהן חיילים בטסט, אחרת כל טסט היה מקבל "מסגרת B לא דיווחה"
    units = [u for u in UNITS if any(s["unit_id"] == u["unit_id"] for s in soldiers)]
    return compute_report(DATE, prev_date, units, soldiers, set(reported), mentions,
                          all_others=all_others, unknown_names=unknown)


def row(report, sid):
    return next(r for r in report["rows"] if r["soldier_id"] == sid)


def codes(report, sid=None):
    return sorted(a["code"] for a in report["alerts"] if sid is None or a.get("soldier_id") == sid)


def m(sid, event, order=1, **kw):
    return {"soldier_id": sid, "event": event, "message_order": order, **kw}


# ---- מקרה רגיל ----
def test_simple_day_all_present_no_alerts():
    rep = run([soldier("1"), soldier("2")], [m("1", "here"), m("2", "here")])
    assert [row(rep, s)["status"] for s in ("1", "2")] == ["present", "present"]
    assert rep["alerts"] == []
    assert rep["valid"] is True
    assert rep["summary"]["present_total"] == 2


def test_status_is_derived_from_event_and_yesterday():
    rep = run([soldier("1", prev="present"), soldier("2", prev="home")],
              [m("1", "at_home"), m("2", "here")])
    assert row(rep, "1")["status"] == "leaving_home"   # בבית + אתמול נוכח = יוצא היום
    assert row(rep, "2")["status"] == "returned"       # פה + אתמול בבית = חזר


# ---- 6.4: לא הוזכר ----
def test_soldier_not_mentioned_is_missing():
    rep = run([soldier("1"), soldier("2")], [m("1", "here")])
    assert row(rep, "2")["status"] is None
    assert row(rep, "2")["source"] == "missing"
    assert codes(rep, "2") == ["soldier_missing"]
    assert rep["valid"] is False


def test_unit_not_reported_one_alert_and_all_missing():
    rep = run([soldier("1"), soldier("2", unit="B"), soldier("3", unit="B")], [m("1", "here")])
    assert row(rep, "2")["status"] is None and row(rep, "3")["status"] is None
    unit_alerts = [a for a in rep["alerts"] if a["code"] == "unit_not_reported"]
    assert len(unit_alerts) == 1 and unit_alerts[0]["unit_id"] == "B"
    assert "(2 חיילים בלי דיווח)" in unit_alerts[0]["message"]
    assert "soldier_missing" not in codes(rep)   # לא התראה לכל חייל, רק אחת למסגרת


def test_all_others_fills_rest_as_here():
    rep = run([soldier("1"), soldier("2"), soldier("3", prev="home")],
              [m("1", "leaving")], all_others={"A": "here"})
    assert row(rep, "1")["status"] == "leaving_home"
    assert row(rep, "2")["status"] == "present" and row(rep, "2")["source"] == "all_others"
    assert row(rep, "3")["status"] == "returned"
    assert rep["alerts"] == []


# ---- 6.5: כמה אזכורים ----
def test_later_message_wins_and_conflict_alert():
    rep = run([soldier("1")], [m("1", "at_home", order=1), m("1", "here", order=2)])
    assert row(rep, "1")["status"] == "present"
    assert codes(rep, "1") == ["conflicting_reports"]


def test_same_event_twice_no_alert():
    rep = run([soldier("1")], [m("1", "here", order=1), m("1", "here", order=2)])
    assert rep["alerts"] == []


# ---- 7: התראות ----
def test_invalid_transition_back_when_was_present():
    rep = run([soldier("1", prev="present")], [m("1", "back")])
    assert row(rep, "1")["status"] == "returned"
    assert codes(rep, "1") == ["invalid_transition"]
    assert rep["valid"] is False


def test_open_shamap_after_closed():
    rep = run([soldier("1", prev="shamap_closed", streak=0)], [m("1", "here")])
    assert row(rep, "1")["status"] == "present"
    assert codes(rep, "1") == ["open_shamap"]
    assert rep["valid"] is True


def test_close_before_flight():
    rep = run([soldier("1", prev="home")], [m("1", "abroad")])
    assert codes(rep, "1") == ["close_before_flight"]


def test_no_flight_alert_after_close_shamap_or_continuing_abroad():
    rep = run([soldier("1", prev="close_shamap"), soldier("2", prev="abroad")],
              [m("1", "abroad"), m("2", "abroad")])
    assert rep["alerts"] == []


def test_back_from_abroad_check_shamap():
    rep = run([soldier("1", prev="abroad")], [m("1", "back")])
    assert row(rep, "1")["status"] == "returned"
    assert codes(rep, "1") == ["check_shamap_after_abroad"]


def test_new_gimelim_with_days():
    rep = run([soldier("1")], [m("1", "gimelim", gimelim_days=3)])
    assert codes(rep, "1") == ["gimelim_new"]


def test_new_gimelim_without_days():
    rep = run([soldier("1")], [m("1", "gimelim")])
    assert codes(rep, "1") == ["gimelim_new", "gimelim_no_days"]


def test_gimelim_continues_within_days_no_alert():
    # דווחו 3 ימים, עבר יום 1, היום יום 2
    rep = run([soldier("1", prev="gimelim", gim_days=3, gim_so_far=1)], [m("1", "gimelim")])
    assert rep["alerts"] == []


def test_gimelim_exceeded():
    # דווחו 2 ימים, עברו 2, היום יום 3
    rep = run([soldier("1", prev="gimelim", gim_days=2, gim_so_far=2)], [m("1", "gimelim")])
    assert codes(rep, "1") == ["gimelim_exceeded"]


def test_return_from_gimelim():
    rep = run([soldier("1", prev="gimelim", gim_days=2, gim_so_far=2)], [m("1", "back")])
    assert codes(rep, "1") == ["check_gimelim_return"]


def test_org_days_within_entitlement():
    # רצף 12 ימי שמ"פ -> זכאות 1. זה היום הראשון.
    rep = run([soldier("1", prev="leaving_home", streak=12)], [m("1", "org_days")])
    assert rep["alerts"] == []


def test_org_days_exceeded():
    # רצף 13 -> זכאות 1. אתמול כבר יום התארגנות אחד, היום השני.
    rep = run([soldier("1", prev="org_days", streak=13, org_used=1)], [m("1", "org_days")])
    assert codes(rep, "1") == ["org_days_exceeded"]


def test_org_days_with_no_entitlement():
    rep = run([soldier("1", prev="home", streak=5)], [m("1", "org_days")])
    assert codes(rep, "1") == ["org_days_exceeded"]


def test_report_gap():
    rep = run([soldier("1")], [m("1", "here")], prev_date="2026-11-07")
    assert codes(rep) == ["report_gap"]


def test_first_report_no_gap_alert():
    rep = run([soldier("1", prev=None)], [m("1", "here")], prev_date=None)
    assert rep["alerts"] == []


def test_unknown_name():
    rep = run([soldier("1")], [m("1", "here")], unknown=[{"name": "גדעון", "unit_id": "A"}])
    assert codes(rep) == ["unknown_name"]
    assert rep["valid"] is False


# ---- קלט לא תקין: התראה, לא קריסה ----
@pytest.mark.parametrize("bad", [
    {"soldier_id": "999", "event": "here", "message_order": 1},
    {"soldier_id": "1", "event": "vacation", "message_order": 1},
    {"event": "here"},
])
def test_invalid_input_becomes_alert(bad):
    rep = run([soldier("1")], [m("1", "here"), bad])
    assert "invalid_input" in codes(rep)
    assert row(rep, "1")["status"] == "present"


# ---- סיכום ----
def test_summary_counts():
    sold = [soldier("1"), soldier("2"), soldier("3", prev="home"), soldier("4", unit="B")]
    rep = run(sold, [m("1", "here"), m("2", "leaving"), m("3", "at_home")])
    assert rep["summary"]["present_total"] == 2            # present + leaving_home
    assert rep["summary"]["by_status"] == {"present": 1, "leaving_home": 1, "home": 1, "missing": 1}
    assert rep["summary"]["by_unit"]["A"] == {"present": 2, "total": 3}
    assert rep["summary"]["by_unit"]["B"] == {"present": 0, "total": 1}


def test_unknown_name_sent_also_as_mention_alerts_once():
    # המודל שלח "דני שמש" גם ב-unknown_names וגם כאזכור. מספיקה התראה אחת (הבדיקה באפליקציה, 14.12)
    rep = run([soldier("S1")], [m("S1", "here"), m("דני שמש", "here")],
              unknown=[{"unit_id": "A", "name": "דני שמש"}])
    assert codes(rep) == ["unknown_name"]


def test_bad_id_without_unknown_name_still_alerts():
    rep = run([soldier("S1")], [m("S1", "here"), m("S99", "here")])
    assert codes(rep) == ["invalid_input"]


def test_unit_with_pasted_message_counts_as_reported():
    # מחלקת קשר לא שלחה הודעה בבסיס הנתונים, והשלישה הדביקה אותה בצ'אט (הבדיקה באפליקציה, 14.12)
    rep = run([soldier("1"), soldier("2", unit="B")], [m("1", "here"), m("2", "here")], reported=("A",))
    assert "unit_not_reported" not in codes(rep)
    assert row(rep, "2")["status"] == "present"


def test_soldier_added_mid_rotation_and_present_gets_shamap_check():
    rep = run([soldier("1"), soldier("9", prev=None)], [m("1", "here"), m("9", "here")])
    assert codes(rep, "9") == ["new_soldier_present"]
    assert codes(rep, "1") == []


def test_first_day_of_rotation_everyone_new_no_alert():
    rep = run([soldier("1", prev=None)], [m("1", "here")], prev_date=None)
    assert codes(rep, "1") == []


def test_new_soldier_will_report_no_shamap_alert():
    rep = run([soldier("1"), soldier("9", prev=None)], [m("1", "here"), m("9", "not_arrived")])
    assert codes(rep, "9") == []
