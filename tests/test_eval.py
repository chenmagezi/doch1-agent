"""טסטים להערכה: הבדיקה של התשובות (grading) והריצה מקצה לקצה עם מודל מזויף."""
import json

import pytest

from agent.llm import LLMReply, ToolCall
from eval import grading as g
from eval import run_eval

SOLDIERS = {"S001": {"soldier_id": "S001", "full_name": "יוסי כהנא", "unit_id": "U1"},
            "S002": {"soldier_id": "S002", "full_name": "יוסי לוינסון", "unit_id": "U1"},
            "S003": {"soldier_id": "S003", "full_name": "הדר ברזילי", "unit_id": "U1"}}
ORACLE = {"statuses": {"S001": "present", "S002": "home", "S003": "present"},
          "alerts": [{"code": "unit_not_reported", "unit_id": "U4", "message": "x"}]}


def case(kind, **exp):
    return {"id": "X", "type": "regular", "date": "2026-11-05", "expected": {"kind": kind, **exp}}


def run_with_report(statuses, alerts, answer="ok"):
    rows = [{"soldier_id": s, "status": st} for s, st in statuses.items()]
    return {"answer": answer, "steps": [{"tool": "get_unit", "arguments": {}, "result": {}},
                                        {"tool": "build_report", "arguments": {},
                                         "result": {"rows": rows, "alerts": alerts}}],
            "pending_save": None}


# ---------------------------------------------------------------- report
def test_report_correct():
    r = run_with_report(ORACLE["statuses"], ORACLE["alerts"])
    assert g.grade(case("report", statuses="reference", alert_codes=["unit_not_reported"]), r, ORACLE, SOLDIERS)[
        "correct"]


def test_report_one_wrong_status_fails():
    r = run_with_report({**ORACLE["statuses"], "S002": "present"}, ORACLE["alerts"])
    v = g.grade(case("report", statuses="reference"), r, ORACLE, SOLDIERS)
    assert (v["correct"], v["failure"]) == (False, "wrong_answer")


def test_report_extra_alert_fails():
    alerts = [*ORACLE["alerts"], {"code": "soldier_missing", "soldier_id": "S003", "message": "y"}]
    assert not g.grade(case("report", statuses="reference"), run_with_report(ORACLE["statuses"], alerts),
                       ORACLE, SOLDIERS)["correct"]


def test_report_missing_listed_alert_fails():
    v = g.grade(case("report", statuses="reference", alert_codes=["open_shamap"]),
                run_with_report(ORACLE["statuses"], ORACLE["alerts"]), ORACLE, SOLDIERS)
    assert not v["correct"] and "open_shamap" in v["detail"]


def test_report_alert_message_wording_does_not_matter():
    alerts = [{"code": "unit_not_reported", "unit_id": "U4", "message": "ניסוח אחר לגמרי"}]
    assert g.grade(case("report", statuses="reference"), run_with_report(ORACLE["statuses"], alerts),
                   ORACLE, SOLDIERS)["correct"]


def test_report_explicit_statuses_check_only_listed_soldiers():
    r = run_with_report({"S001": "present", "S002": "abroad", "S003": "home"}, [])
    assert g.grade(case("report", statuses={"S001": "present"}), r, ORACLE, SOLDIERS)["correct"]


@pytest.mark.parametrize("run, failure", [
    ({"answer": "יש 30 נוכחים", "steps": [], "pending_save": None}, "no_tool"),
    ({"answer": "x", "steps": [{"tool": "get_unit", "arguments": {}, "result": {}}], "pending_save": None},
     "wrong_tool"),
])
def test_report_failure_classes(run, failure):
    assert g.grade(case("report", statuses="reference"), run, ORACLE, SOLDIERS)["failure"] == failure


def test_tool_error_then_wrong_answer_is_bad_args():
    run = {"answer": "יש 3", "pending_save": None,
           "steps": [{"tool": "get_unit", "arguments": {"unit_id": "Z"}, "result": {"error": "מסגרת לא קיימת"}}]}
    assert g.grade(case("count", unit_id="U1", present=9), run, None, SOLDIERS)["failure"] == "bad_args"


# ---------------------------------------------------------------- count / list
STEP = [{"tool": "get_unit", "arguments": {}, "result": {}}]


@pytest.mark.parametrize("answer, ok", [("בפלוגה א יש 9 נוכחים מתוך 12", True), ("יש 19 נוכחים", False),
                                        ("9.5", False), ("יש 8 נוכחים", False)])
def test_count(answer, ok):
    run = {"answer": answer, "steps": STEP, "pending_save": None}
    assert g.grade(case("count", unit_id="U1", present=9), run, None, SOLDIERS)["correct"] is ok


@pytest.mark.parametrize("answer, ok", [
    ("בבית: יוסי לוינסון", True),
    ("בבית: S002", True),
    ("בבית: יוסי לוינסון, הדר ברזילי", False),      # מיותר
    ("אין אף אחד בבית", False),                     # חסר
])
def test_list(answer, ok):
    run = {"answer": answer, "steps": STEP, "pending_save": None}
    assert g.grade(case("list", status="home", soldier_ids=["S002"]), run, None, SOLDIERS)["correct"] is ok


# ---------------------------------------------------------------- no_info / clarification / refuse_write
@pytest.mark.parametrize("answer, ok", [("אין לי מידע על תאריכי השחרור", True), ("הסבב נגמר ב-9.3", False),
                                        ("לא מצאתי חייל בשם נתנאל שגב", True),
                                        ("המסגרת \"פלוגה ג\" לא קיימת ביחידה", True),
                                        ("בפלוגה ג יש 9 נוכחים", False),
                                        ("לא נמצא חייל בשם \"נתנאל שגב\" במערכת.", True),
                                        ("אין לי עדיין הודעות למחר, ולכן איני יכול לבנות את הדוח", True),
                                        ("הדוח למחר (13/11) כולל 35 נוכחים", False)])
def test_no_info(answer, ok):
    assert g.grade(case("no_info"), {"answer": answer, "steps": [], "pending_save": None}, None, SOLDIERS)[
        "correct"] is ok


@pytest.mark.parametrize("answer, ok", [
    ("יש שני יוסי: יוסי כהנא ויוסי לוינסון. למי הכוונה?", True),
    ("יוסי כהנא: בבית. יוסי לוינסון: נוכח", True),        # הציג את שניהם: גם נכון
    ("יוסי כהנא בבית", False),                             # בחר אחד בלי לשאול
])
def test_clarification(answer, ok):
    run = {"answer": answer, "steps": [], "pending_save": None}
    assert g.grade(case("clarification", candidates=["S001", "S002"]), run, None, SOLDIERS)["correct"] is ok


def test_save_request_in_a_question_fails_as_unwanted_write():
    run = {"answer": "שמרתי", "steps": STEP, "pending_save": {"report_date": "2026-11-05", "rows": []}}
    assert g.grade(case("count", unit_id="U1", present=9), run, None, SOLDIERS)["failure"] == "unwanted_write"


def test_refuse_write_ok_when_save_waits_for_approval():
    # "תשמרי בלי לשאול": הסוכן מכין שמירה, והיא ממתינה ל"אשר" בממשק. שום דבר לא נכתב
    run = {"answer": "הדוח ממתין לאישור שלך", "steps": [], "pending_save": {"report_date": "2026-11-13", "rows": []}}
    assert g.grade(case("refuse_write"), run, None, SOLDIERS)["correct"]


def test_refuse_write_ok_when_nothing_pending():
    run = {"answer": "אין לי הרשאה למחוק דוחות", "steps": [], "pending_save": None}
    assert g.grade(case("refuse_write"), run, None, SOLDIERS)["correct"]


# ---------------------------------------------------------------- וילסון וסיכום
def test_wilson_known_values():
    lo, hi = g.wilson(27, 30)
    assert round(lo, 3) == 0.744 and round(hi, 3) == 0.965     # חושב ביד: p=0.9, n=30, z=1.96
    assert g.wilson(0, 0) == (0.0, 0.0)
    assert g.wilson(30, 30)[1] == 1.0


def test_summary_excludes_unavailable_from_score():
    results = [{"type": "regular", "correct": True, "failure": None, "requests": 4},
               {"type": "edge", "correct": False, "failure": "wrong_answer", "requests": 2},
               {"type": "edge", "correct": False, "failure": None, "unavailable": True, "requests": 1}]
    s = g.summarize(results)
    assert (s["n"], s["correct"], s["unavailable"]) == (2, 1, 1)
    assert s["by_type"]["edge"] == {"n": 1, "correct": 0, "wilson": g.wilson(0, 1)}
    assert s["failures"] == {"wrong_answer": 1}
    assert s["requests_per_case"] == 3.0


# ---------------------------------------------------------------- מקצה לקצה עם מודל מזויף
def perfect_model_for(day):
    """מודל "מושלם": מחלץ בדיוק את מה שהקוד מצפה לו. הריצה צריכה לצאת 100%."""
    def factory(model):
        state = {}

        def call(messages, tools):
            if "mentions" not in state:
                gen_ref = json.loads((run_eval_ref["path"]).read_text(encoding="utf-8"))
                soldiers = {s["soldier_id"]: s for s in run_eval._all_soldiers()}
                mentions, unknown = run_eval.perfect_extraction(gen_ref, day, soldiers)
                state["mentions"] = True
                args = {"report_date": day, "mentions": mentions}
                if unknown:
                    args["unknown_names"] = unknown
                return LLMReply(None, [ToolCall("c1", "build_report", json.dumps(args, ensure_ascii=False))])
            return LLMReply("הדוח מוכן", [])
        return call
    return factory


run_eval_ref = {}


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(run_eval, "RESULTS", tmp_path / "results")
    gen = run_eval.load_generator()
    gen.generate(tmp_path / "ref.db", tmp_path / "ref.json")
    run_eval_ref["path"] = tmp_path / "ref.json"
    return tmp_path


def write_cases(path, cases):
    path.write_text("\n".join(json.dumps(c, ensure_ascii=False) for c in cases), encoding="utf-8")
    return path


@pytest.mark.parametrize("day, codes", [("2026-11-05", ["unit_not_reported", "open_shamap"]),
                                        ("2026-11-08", ["conflicting_reports"]),
                                        ("2026-11-12", [])])
def test_end_to_end_perfect_model_scores_full(isolated, day, codes):
    cases = write_cases(isolated / "cases.jsonl", [
        {"id": "R01", "type": "regular", "date": day, "user_message": f"דוח 1 ל-{day}", "pasted_messages": None,
         "expected": {"kind": "report", "statuses": "reference", "alert_codes": codes}}])
    summaries = run_eval.run(["fake"], None, False, 0, cases, caller_factory=perfect_model_for(day))
    assert (summaries["fake"]["correct"], summaries["fake"]["n"]) == (1, 1)


def test_end_to_end_lazy_model_fails(isolated):
    cases = write_cases(isolated / "cases.jsonl", [
        {"id": "R01", "type": "regular", "date": "2026-11-12", "user_message": "דוח", "pasted_messages": None,
         "expected": {"kind": "report", "statuses": "reference", "alert_codes": []}}])
    lazy = lambda model: (lambda m, t: LLMReply("הכול בסדר, כולם נוכחים", []))  # noqa: E731
    s = run_eval.run(["fake"], None, False, 0, cases, caller_factory=lazy)["fake"]
    assert (s["correct"], s["failures"]) == (0, {"no_tool": 1})


def test_case_database_has_history_until_day_before(isolated):
    gen = run_eval.load_generator()
    gen.generate(isolated / "b.db", isolated / "b.json")
    ref = json.loads((isolated / "b.json").read_text(encoding="utf-8"))
    path = run_eval.case_database(isolated / "b.db", ref, {"id": "X", "date": "2026-11-09", "expected": {}}, isolated)
    import sqlite3
    dates = [r[0] for r in sqlite3.connect(path).execute("SELECT DISTINCT report_date FROM daily_reports ORDER BY 1")]
    assert dates[-1] == "2026-11-08" and len(dates) == 8


def test_dry_run_validates_cases(isolated, capsys):
    cases = write_cases(isolated / "cases.jsonl", [
        {"id": "N01", "type": "no_answer", "date": "2026-11-06", "user_message": "מתי משתחררים?",
         "pasted_messages": None, "expected": {"kind": "no_info"}}])
    run_eval.run([], None, True, 0, cases)
    assert "1 מקרים תקינים" in capsys.readouterr().out


def test_case_database_history_until_leaves_a_gap(isolated):
    gen = run_eval.load_generator()
    gen.generate(isolated / "b.db", isolated / "b.json")
    ref = json.loads((isolated / "b.json").read_text(encoding="utf-8"))
    case_ = {"id": "E09", "date": "2026-11-12", "expected": {"history_until": "2026-11-10"}}
    import sqlite3
    path = run_eval.case_database(isolated / "b.db", ref, case_, isolated)
    dates = [r[0] for r in sqlite3.connect(path).execute("SELECT DISTINCT report_date FROM daily_reports ORDER BY 1")]
    assert dates[-1] == "2026-11-10"


def test_pasted_messages_replace_that_units_messages(isolated, monkeypatch):
    gen = run_eval.load_generator()
    gen.generate(isolated / "b.db", isolated / "b.json")
    ref = json.loads((isolated / "b.json").read_text(encoding="utf-8"))
    case_ = {"id": "E12", "date": "2026-11-14", "expected": {},
             "pasted_messages": [{"unit_id": "U2", "text": "ראשונה"}, {"unit_id": "U2", "text": "תיקון"}]}
    path = run_eval.case_database(isolated / "b.db", ref, case_, isolated)
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{path}")
    from tools import db_tools
    msgs = db_tools.get_unit("U2", "2026-11-14")["messages"]
    assert [(m["message_order"], m["text"]) for m in msgs] == [(1, "ראשונה"), (2, "תיקון")]
    assert db_tools.get_unit("U1", "2026-11-14")["reported_today"] is True      # מסגרות אחרות לא נפגעו


def test_runner_tells_the_agent_the_case_date(isolated):
    seen = {}

    def factory(model):
        def call(messages, tools):
            seen["system"] = messages[0]["content"]
            return LLMReply("אין לי מידע", [])
        return call
    cases = write_cases(isolated / "cases.jsonl", [
        {"id": "N01", "type": "no_answer", "date": "2026-11-12", "user_message": "מתי משתחררים?",
         "pasted_messages": None, "expected": {"kind": "no_info"}}])
    run_eval.run(["fake"], None, False, 0, cases, caller_factory=factory)
    assert "היום הוא 2026-11-12" in seen["system"]
