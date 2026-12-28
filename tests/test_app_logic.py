"""טסטים ללוגיקה של המסך (CLAUDE.md 10). app.py עצמו רק מציג, וכל ההחלטות כאן."""
import csv
import io

import app_logic as al

UNITS = {"U1": "פלוגה א", "U2": "פלוגה ב"}


def report(rows, alerts=(), summary=None):
    return {"report_date": "2026-11-05", "rows": rows, "alerts": list(alerts), "valid": True,
            "summary": summary or {"by_unit": {"U1": {"present": 1, "total": 2}, "U2": {"present": 0, "total": 1}}}}


def row(sid, unit, status, prev="present", gim=None, name=None):
    from tools import rules
    return {"soldier_id": sid, "full_name": name or f"חייל {sid}", "unit_id": unit, "yesterday_status": prev,
            "status": status, "status_label": rules.label(status), "gimelim_days": gim, "source": "mentioned"}


REP = report([row("S1", "U1", "present"), row("S2", "U1", "gimelim", gim=3), row("S3", "U2", None, prev=None)],
             alerts=[{"code": "soldier_missing", "soldier_id": "S3", "message": "חסר דיווח על חייל S3"}])


# ---------------------------------------------------------------- איזה דוח להציג
def test_latest_report_takes_last_successful_build_report():
    steps = [{"tool": "build_report", "arguments": {}, "result": {"error": "x"}},
             {"tool": "get_unit", "arguments": {}, "result": {"soldiers": []}},
             {"tool": "build_report", "arguments": {}, "result": REP}]
    assert al.latest_report(steps) is REP


def test_latest_report_none_when_no_report():
    assert al.latest_report([{"tool": "lookup_soldier", "arguments": {}, "result": {"match": {}}}]) is None
    assert al.latest_report([{"tool": "build_report", "arguments": {}, "result": {"error": "x"}}]) is None


# ---------------------------------------------------------------- הטבלה
def test_table_rows_in_hebrew_with_labels():
    table = al.report_table(REP, UNITS)
    assert table[0] == {"מספר": "S1", "שם": "חייל S1", "מסגרת": "פלוגה א", "אתמול": "נוכח",
                        "סטטוס": "נוכח", "ימי גימלים": None}
    assert table[1]["סטטוס"] == "גימלים" and table[1]["ימי גימלים"] == 3
    assert table[2]["סטטוס"] == "חסר דיווח" and table[2]["אתמול"] == "אין דוח קודם"


def test_status_options_are_all_labels_plus_missing():
    from tools import rules
    assert set(al.STATUS_OPTIONS) == {label for label, _ in rules.STATUSES.values()} | {"חסר דיווח"}


def test_edited_table_converts_back_to_codes_for_save():
    table = al.report_table(REP, UNITS)
    table[2]["סטטוס"] = "יתייצב בהמשך"            # השלישה תיקנה ביד את מי שחסר
    assert al.rows_for_save(table) == [
        {"soldier_id": "S1", "status": "present", "gimelim_days": None},
        {"soldier_id": "S2", "status": "gimelim", "gimelim_days": 3},
        {"soldier_id": "S3", "status": "will_report", "gimelim_days": None},
    ]


def test_missing_status_stays_none_so_save_refuses_it():
    assert al.rows_for_save(al.report_table(REP, UNITS))[2]["status"] is None


def test_gimelim_days_from_editor_float_or_empty():
    table = al.report_table(REP, UNITS)
    table[1]["ימי גימלים"] = 4.0                    # טבלה עריכה מחזירה לפעמים float
    table[0]["ימי גימלים"] = float("nan")          # ותא ריק כ-NaN
    saved = al.rows_for_save(table)
    assert saved[1]["gimelim_days"] == 4 and isinstance(saved[1]["gimelim_days"], int)
    assert saved[0]["gimelim_days"] is None


# ---------------------------------------------------------------- גרף, התראות, CSV
def test_present_by_unit_uses_unit_names():
    assert al.present_by_unit(REP, UNITS) == {"פלוגה א": 1, "פלוגה ב": 0}


def test_alert_messages():
    assert al.alert_messages(REP) == ["חסר דיווח על חייל S3"]


def test_csv_opens_in_excel_with_hebrew():
    data = al.to_csv(al.report_table(REP, UNITS))
    assert data.startswith(b"\xef\xbb\xbf")         # BOM, כדי ש-Excel יזהה UTF-8
    rows = list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"))))
    assert rows[0]["שם"] == "חייל S1" and rows[1]["ימי גימלים"] == "3"


# ---------------------------------------------------------------- שאלות לדוגמה והדבקה
def test_example_questions_short_labels_full_questions():
    qs = al.example_questions("2026-11-07")
    assert len(qs) == 3
    assert all(len(label) <= 22 for label, _ in qs)            # נכנס בכפתור בלי להיחתך
    assert all("2026-11-07" in q for _, q in qs)


def test_display_order_puts_name_on_the_right():
    assert al.DISPLAY_ORDER[-1] == "מספר" and al.DISPLAY_ORDER[-2] == "שם"
    assert sorted(al.DISPLAY_ORDER) == sorted(al.EDITOR_COLUMNS)


def test_gimelim_days_pandas_na_is_empty():
    import pandas as pd
    table = al.report_table(REP, UNITS)
    table[0]["ימי גימלים"] = pd.NA
    assert al.rows_for_save(table)[0]["gimelim_days"] is None


def test_pasted_messages_are_appended_as_data():
    q = al.with_pasted("תכיני דוח", "  יוסי - בבית  ")
    assert q.startswith("תכיני דוח") and "יוסי - בבית" in q
    assert al.with_pasted("תכיני דוח", "   ") == "תכיני דוח"


def test_gimelim_cell_is_empty_text_not_none():
    assert al.gimelim_cell(None) == "" and al.gimelim_cell(float("nan")) == ""
    assert al.gimelim_cell(3) == "3"


def test_gimelim_typed_as_text_converts_to_int_and_bad_text_is_left_for_save_to_refuse():
    table = al.report_table(REP, UNITS)
    table[1]["ימי גימלים"] = "5"
    table[0]["ימי גימלים"] = "שלושה"
    saved = al.rows_for_save(table)
    assert saved[1]["gimelim_days"] == 5
    assert saved[0]["gimelim_days"] == "שלושה"


# ---------------------------------------------------------------- דוח מלא או חישוב עזר
def rows_with(sources, unit="U1"):
    return [{**row(f"S{i}", unit, None if src == "missing" else "present"), "source": src}
            for i, src in enumerate(sources)]


def test_partial_report_for_a_question_is_not_shown_as_doch1():
    rep = report(rows_with(["mentioned", "mentioned"] + ["missing"] * 10))
    assert al.is_full_report(rep) is False


def test_full_report_with_one_missing_soldier_is_shown():
    rep = report(rows_with(["mentioned"] * 11 + ["missing"]))
    assert al.is_full_report(rep) is True


def test_units_that_did_not_report_do_not_count_against_coverage():
    rows = rows_with(["mentioned"] * 12, "U1") + rows_with(["missing"] * 12, "U2")
    rep = report(rows, alerts=[{"code": "unit_not_reported", "unit_id": "U2", "message": "x"}])
    assert al.is_full_report(rep) is True


def test_exactly_half_counts_as_full():
    assert al.is_full_report(report(rows_with(["mentioned"] * 6 + ["missing"] * 6))) is True


def test_no_reporting_units_is_not_a_report():
    rep = report(rows_with(["missing"] * 3), alerts=[{"code": "unit_not_reported", "unit_id": "U1", "message": "x"}])
    assert al.is_full_report(rep) is False


# ---------------------------------------------------------------- סיכום במספרים
def test_status_counts_by_unit():
    counts = al.status_counts_by_unit(REP, UNITS)
    assert counts[0] == {"מסגרת": "פלוגה א", "נוכחים": "1 מתוך 2", "נוכח": 1, "גימלים": 1, "חסר דיווח": 0}
    assert counts[1] == {"מסגרת": "פלוגה ב", "נוכחים": "0 מתוך 1", "נוכח": 0, "גימלים": 0, "חסר דיווח": 1}


def test_status_counts_only_show_statuses_that_appear():
    assert "בחו\"ל" not in al.status_counts_by_unit(REP, UNITS)[0]


def test_counts_add_up_to_unit_size():
    for line in al.status_counts_by_unit(REP, UNITS):
        total = int(line["נוכחים"].split()[-1])
        assert sum(v for k, v in line.items() if k not in ("מסגרת", "נוכחים")) == total


def test_present_chart_rows_explicit_columns():
    assert al.present_chart_rows(REP, UNITS) == [{"מסגרת": "פלוגה א", "נוכחים": 1}, {"מסגרת": "פלוגה ב", "נוכחים": 0}]


# ---------------------------------------------------------------- דוח של מסגרת אחת
def two_units(u1_sources, u2_sources):
    second = [{**r, "soldier_id": "T" + r["soldier_id"]} for r in rows_with(u2_sources, "U2")]

    def totals(sources):
        return {"present": sources.count("mentioned"), "total": len(sources)}
    return report(rows_with(u1_sources, "U1") + second,
                  summary={"by_unit": {"U1": totals(u1_sources), "U2": totals(u2_sources)}})


def test_single_unit_report_shows_only_that_unit():
    rep = two_units(["missing"] * 12, ["mentioned"] * 11 + ["missing"])     # "דוח 1 רק של מחלקת קשר"
    assert al.focus_units(rep) == ["U2"]
    part = al.restrict(rep, ["U2"])
    assert {r["unit_id"] for r in part["rows"]} == {"U2"}
    assert part["summary"]["present_total"] == 11 and list(part["summary"]["by_unit"]) == ["U2"]


def test_full_report_keeps_all_units_even_a_weak_one():
    rep = two_units(["mentioned"] * 12, ["mentioned"] * 4 + ["missing"] * 8)
    assert al.focus_units(rep) == ["U1", "U2"]


def test_question_about_one_soldier_shows_nothing():
    rep = two_units(["mentioned"] + ["missing"] * 11, ["missing"] * 12)
    assert al.focus_units(rep) == []


def test_restrict_keeps_general_alerts_and_drops_other_units():
    rep = {**REP, "alerts": [{"code": "report_gap", "message": "חסר דוח"},
                             {"code": "soldier_missing", "soldier_id": "S3", "message": "חסר S3"},
                             {"code": "unit_not_reported", "unit_id": "U1", "message": "U1 לא דיווחה"}]}
    assert [a["message"] for a in al.restrict(rep, ["U2"])["alerts"]] == ["חסר דוח", "חסר S3"]


# ---------------------------------------------------------------- התראות לפי מסגרת
def test_alerts_grouped_general_first_then_unit_order():
    rep = {**REP, "alerts": [{"code": "soldier_missing", "soldier_id": "S3", "message": "חסר S3"},
                             {"code": "report_gap", "message": "חסר דוח"},
                             {"code": "gimelim_new", "soldier_id": "S2", "message": "גימלים S2"}]}
    assert al.alerts_by_unit(rep, UNITS) == [("כללי", ["חסר דוח"]), ("פלוגה א", ["גימלים S2"]),
                                             ("פלוגה ב", ["חסר S3"])]


# ---------------------------------------------------------------- מי לבדיקה
REVIEW_REP = {**REP, "alerts": REP["alerts"] + [{"code": "gimelim_new", "soldier_id": "S2", "message": "לבדוק גימלים"}]}


def test_review_reasons_missing_and_alerts():
    reasons = al.review_reasons(REVIEW_REP)
    assert set(reasons) == {"S2", "S3"}
    assert "חסר דיווח" in reasons["S3"] and "לבדוק גימלים" in reasons["S2"]
    assert reasons["S3"].count("חסר") == 1                       # "חסר דיווח" לא מופיע פעמיים


def test_editor_table_puts_review_rows_first_and_can_filter():
    table = al.editor_table(REVIEW_REP, UNITS)
    assert [t["מספר"] for t in table] == ["S2", "S3", "S1"]
    assert [t["מספר"] for t in al.editor_table(REVIEW_REP, UNITS, only_review=True)] == ["S2", "S3"]


def test_merge_edits_from_filtered_table():
    full = al.editor_table(REVIEW_REP, UNITS)
    edited = [dict(t) for t in al.editor_table(REVIEW_REP, UNITS, only_review=True)]
    edited[1]["סטטוס"] = "בבית"
    merged = al.merge_edits(full, edited)
    assert len(merged) == 3 and next(t for t in merged if t["מספר"] == "S3")["סטטוס"] == "בבית"


def test_csv_leaves_out_review_column():
    data = al.to_csv(al.editor_table(REVIEW_REP, UNITS)).decode("utf-8-sig")
    assert "לבדיקה" not in data.splitlines()[0]


def test_fixed_soldier_marked_handled_and_stays_in_place():
    table = al.editor_table(REVIEW_REP, UNITS)
    original = {t["מספר"]: t["סטטוס"] for t in table}
    assert al.still_to_check(table) == 2
    table[1]["סטטוס"] = "נוכח"                      # S3 היה "חסר דיווח", והשלישה עדכנה
    marked = al.mark_handled(table, original)
    assert [t["מספר"] for t in marked] == ["S2", "S3", "S1"]
    assert marked[1]["לבדיקה"].startswith("✅") and "חסר דיווח" in marked[1]["לבדיקה"]
    assert al.still_to_check(marked) == 1


def test_changing_back_restores_the_warning():
    table = al.editor_table(REVIEW_REP, UNITS)
    original = {t["מספר"]: t["סטטוס"] for t in table}
    table[1]["סטטוס"] = "נוכח"
    marked = al.mark_handled(table, original)
    marked[1]["סטטוס"] = "חסר דיווח"
    again = al.mark_handled(marked, original)
    assert again[1]["לבדיקה"].startswith("⚠️") and again[1]["לבדיקה"].count("⚠️") == 1


def test_status_counts_end_with_total_row():
    total = al.status_counts_by_unit(REP, UNITS)[-1]
    assert total == {"מסגרת": 'סה"כ', "נוכחים": "1 מתוך 3", "נוכח": 1, "גימלים": 1, "חסר דיווח": 1}


def test_single_unit_has_no_total_row():
    part = al.restrict(REP, ["U1"])
    assert [line["מסגרת"] for line in al.status_counts_by_unit(part, UNITS)] == ["פלוגה א"]


# ---------------------------------------------------------------- שינוי סטטוס דרך הסוכן
def test_proposed_edits_only_changed_rows():
    pending = {"report_date": "2026-11-05", "rows": [
        {"soldier_id": "S1", "status": "present"},                       # כמו בדוח: לא שינוי
        {"soldier_id": "S3", "status": "home"},                          # היה חסר דיווח: שינוי
        {"soldier_id": "S99", "status": "home"},                         # לא בדוח
        {"soldier_id": "S2", "status": "vacation"}]}                     # סטטוס לא מוכר
    edits = al.proposed_edits(pending, REP)
    assert edits == [{"soldier_id": "S3", "status": "home", "status_label": "בבית", "gimelim_days": None}]
    assert al.proposed_edits(None, REP) == [] and al.proposed_edits(pending, None) == []


def test_apply_status_edits_changes_only_that_soldier():
    table = al.editor_table(REVIEW_REP, UNITS)
    out = al.apply_status_edits(table, [{"soldier_id": "S3", "status": "gimelim", "status_label": "גימלים",
                                         "gimelim_days": 2},
                                        {"soldier_id": "S99", "status": "home", "status_label": "בבית"}])
    s3 = next(t for t in out if t["מספר"] == "S3")
    assert s3["סטטוס"] == "גימלים" and s3["ימי גימלים"] == 2
    assert [t["סטטוס"] for t in out if t["מספר"] != "S3"] == [t["סטטוס"] for t in table if t["מספר"] != "S3"]


def test_help_has_example_questions():
    assert "שאלות לדוגמה" in al.HELP_TEXT and "אשר ושמור" in al.HELP_TEXT


def test_report_headline_counts_present_and_checks():
    line = al.report_headline(REP)
    assert "1 נוכחים מתוך 3" in line and "דברים לבדוק" in line


def test_report_headline_without_alerts():
    assert "אין מה לבדוק" in al.report_headline({**REP, "alerts": []})
