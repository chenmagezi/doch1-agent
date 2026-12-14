"""
הרצת ההערכה (CLAUDE.md 11): כל מקרה מ-eval/cases.jsonl, על כל מודל, בשיחה חדשה ועל עותק טרי של בסיס הנתונים.

    python eval/run_eval.py                         # כל המקרים, כל המודלים מ-LLM_MODELS
    python eval/run_eval.py --models gemini-3.5-flash-lite --only R01 E03
    python eval/run_eval.py --dry-run               # בלי מודל: בודק שהקובץ תקין ושהתשובות הצפויות מחושבות

פלט: eval/results/<model>_<time>.jsonl (שורה לכל מקרה) ו-eval/results/summary_<time>.md (טבלה לדוח).
ההערכה רצה תמיד על SQLite מקומי, גם אם בהגדרות יש Supabase, כדי שכל מקרה יתחיל מאותו מצב.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agent import llm, loop, settings  # noqa: E402
from eval.grading import FAILURE_CLASSES, grade, summarize  # noqa: E402
from tools import db_tools  # noqa: E402

CASES = ROOT / "eval" / "cases.jsonl"
RESULTS = ROOT / "eval" / "results"
STATUS_TO_EVENT = {"present": "here", "leaving_home": "leaving", "home": "at_home", "returned": "back",
                   "will_report": "not_arrived"}


def load_generator():
    spec = importlib.util.spec_from_file_location("generate", ROOT / "data" / "generate.py")
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    return gen


def load_cases(path: Path = CASES) -> list[dict]:
    cases = []
    for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if line.strip():
            try:
                cases.append(json.loads(line))
            except json.JSONDecodeError as e:
                sys.exit(f"שורה {i} ב-{path.name} היא לא JSON תקין: {e}")
    ids = [c["id"] for c in cases]
    if len(ids) != len(set(ids)):
        sys.exit("יש מקרים עם אותו id")
    return cases


def case_database(base_db: Path, ref: dict, case_or_day, folder: Path) -> Path:
    """עותק טרי לכל מקרה (CLAUDE.md 11):
    - היסטוריה עד הדוח שלפני התאריך, או עד expected.history_until (מקרה של יום שלא נשמר).
      חובה: חלון ההודעות מתחיל בדוח השמור האחרון.
    - pasted_messages מחליפות את ההודעות של אותה מסגרת באותו יום, כדי שלסוכן יהיה מקור אחד בלבד."""
    case = case_or_day if isinstance(case_or_day, dict) else {"id": case_or_day, "date": case_or_day,
                                                               "expected": {}}
    day = case["date"]
    until = case["expected"].get("history_until")
    path = folder / f"case_{case['id']}.db"
    shutil.copy(base_db, path)
    con = sqlite3.connect(path)
    try:
        have = {r[0] for r in con.execute("SELECT DISTINCT report_date FROM daily_reports")}
        rows = [(d, sid, st, gim, f"{d}T11:00") for d, statuses in ref["truth"].items()
                if d < day and d not in have and (until is None or d <= until)
                for sid, (st, gim) in statuses.items()]
        con.executemany("INSERT INTO daily_reports (report_date, soldier_id, status, gimelim_days, source, saved_at) "
                        "VALUES (?, ?, ?, ?, 'generated', ?)", rows)
        pasted = case.get("pasted_messages") or []
        for unit_id in {p["unit_id"] for p in pasted}:
            con.execute("DELETE FROM messages WHERE unit_id = ? AND report_date = ?", (unit_id, day))
        for i, p in enumerate(pasted):
            con.execute("INSERT INTO messages (report_date, unit_id, sender, sent_at, text) VALUES (?, ?, ?, ?, ?)",
                        (day, p["unit_id"], "מפקד", f"{day}T09:{i * 10:02d}", p["text"]))
        con.commit()
    finally:
        con.close()
    return path


def perfect_extraction(ref: dict, day: str, soldiers: dict[str, dict]) -> tuple[list, list]:
    """מה שמודל מושלם היה מחלץ מההודעות של day. משמש לחישוב ההתראות הצפויות, לא כתשובה של המודל."""
    days = sorted(ref["truth"])
    prev = days[days.index(day) - 1]
    anomalies = ref["days"][day]["anomalies"]
    missing_units = {a["unit_id"] for a in anomalies if a["code"] == "unit_not_reported"}
    missing_soldiers = {a["soldier_id"] for a in anomalies if a["code"] == "soldier_missing"}
    invalid_back = {a["soldier_id"] for a in anomalies if a["code"] == "invalid_transition"}
    corrected = {a["soldier_id"] for a in anomalies if a["code"] == "conflicting_reports"}
    mentions = []
    for sid, s in soldiers.items():
        if s["unit_id"] in missing_units or sid in missing_soldiers:
            continue
        status, gim = ref["truth"][day][sid]
        mention = {"soldier_id": sid, "event": "back" if sid in invalid_back else STATUS_TO_EVENT.get(status, status),
                   "message_order": 2}
        if gim and ref["truth"][prev][sid][0] != "gimelim":
            mention["gimelim_days"] = gim
        if sid in corrected:
            mentions.append({"soldier_id": sid, "event": "at_home", "message_order": 1})
        mentions.append(mention)
    unknown = [{"name": a["name"], "unit_id": a["unit_id"]} for a in anomalies if a["code"] == "unknown_name"]
    return mentions, unknown


def oracle_for(case: dict, ref: dict, soldiers: dict) -> dict | None:
    """הדוח הצפוי, מחושב בקוד על אותו בסיס נתונים שהסוכן רואה."""
    exp = case["expected"]
    # מקרים עם סטטוסים מפורשים (הודעה מודבקת, יום שלא נשמר): הצפוי כבר חושב בקוד ב-make_expected.py
    if exp["kind"] != "report" or exp.get("statuses", "reference") != "reference" or exp.get("history_until"):
        return None
    mentions, unknown = perfect_extraction(ref, case["date"], soldiers)
    rep = db_tools.build_report(case["date"], mentions, unknown_names=unknown)
    if "error" in rep:
        sys.exit(f"{case['id']}: החישוב של התשובה הצפויה נכשל: {rep['error']}")
    statuses = {sid: st for sid, st in ref["days"][case["date"]]["expected_status"].items()}
    built = {r["soldier_id"]: r["status"] for r in rep["rows"]}
    if built != statuses:      # המחולל ו-build_report חייבים להסכים, אחרת ההשוואה לא שווה כלום
        sys.exit(f"{case['id']}: המחולל ו-build_report לא מסכימים על {case['date']}. להריץ את הטסטים.")
    return {"statuses": statuses, "alerts": rep["alerts"]}


def question_for(case: dict) -> str:
    """ההודעות המודבקות כבר נמצאות בבסיס הנתונים של המקרה (case_database), ולכן השאלה היא רק מה שהשלישה כתבה."""
    return case["user_message"]


def run(models: list[str], only: set[str] | None, dry_run: bool, pause: float, cases_path: Path = CASES,
        caller_factory=None) -> dict:
    """caller_factory: לטסטים, כפיל של המודל. באמת: llm.make_caller."""
    settings.load_env()
    cases = [c for c in load_cases(cases_path) if not only or c["id"] in only]
    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    RESULTS.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="doch1_eval_"))
    gen = load_generator()
    base_db, ref_path = work / "base.db", work / "reference.json"
    gen.generate(base_db, ref_path)
    ref = json.loads(ref_path.read_text(encoding="utf-8"))
    os.environ.pop("DATABASE_URL_RO", None)       # הערכה תמיד על SQLite מקומי

    summaries = {}
    for model in ([] if dry_run else models) or ["(dry-run)"]:
        caller = None if dry_run else (caller_factory or llm.make_caller)(model)
        out_path = RESULTS / f"{model.replace('/', '_')}_{stamp}.jsonl"
        results = []
        for i, case in enumerate(cases, 1):
            os.environ["DATABASE_URL"] = f"sqlite:///{case_database(base_db, ref, case, work)}"
            soldiers = {s["soldier_id"]: s for s in _all_soldiers()}
            oracle = oracle_for(case, ref, soldiers)
            if dry_run:
                print(f"[{i}/{len(cases)}] {case['id']} ({case['type']}, {case['expected']['kind']}): תקין")
                continue
            started = time.time()
            res = loop.run_agent(question_for(case), caller, today=case["date"])
            verdict = ({"correct": False, "failure": None, "detail": res["error"]} if res["unavailable"]
                       else grade(case, res, oracle, soldiers))
            row = {"id": case["id"], "type": case["type"], "kind": case["expected"]["kind"], "model": model,
                   "unavailable": res["unavailable"], "requests": res["requests"],
                   "seconds": round(time.time() - started, 1), **verdict,
                   "answer": res["answer"], "error": res["error"],
                   "tools": [s["tool"] for s in res["steps"]]}
            results.append(row)
            with out_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
            mark = "~" if row["unavailable"] else ("✓" if row["correct"] else "✗")
            print(f"[{i}/{len(cases)}] {mark} {case['id']} {row['detail'][:100]}")
            time.sleep(pause)     # 15 בקשות לדקה במכסה החינמית
        if not dry_run:
            summaries[model] = summarize(results)
    if dry_run:
        print(f"\n{len(cases)} מקרים תקינים. התשובות הצפויות חושבו בקוד.")
        return {}
    report = summary_markdown(summaries)
    (RESULTS / f"summary_{stamp}.md").write_text(report, encoding="utf-8")
    print("\n" + report)
    return summaries


def _all_soldiers() -> list[dict]:
    from tools import db
    with db.ro_connection() as con:
        return con.all("SELECT soldier_id, full_name, unit_id FROM soldiers ORDER BY soldier_id")


def summary_markdown(summaries: dict[str, dict]) -> str:
    lines = ["| מודל | נכונים | שיעור | רווח וילסון 95% | regular | edge | no_answer | לא זמינים | בקשות למקרה |",
             "|---|---|---|---|---|---|---|---|---|"]
    for model, s in summaries.items():
        lo, hi = s["wilson"]
        rate = s["correct"] / s["n"] if s["n"] else 0

        def by(t, s=s):
            v = s["by_type"].get(t)
            return f"{v['correct']}/{v['n']}" if v else "-"
        lines.append(f"| {model} | {s['correct']}/{s['n']} | {rate:.0%} | {lo:.0%}–{hi:.0%} | {by('regular')} | "
                     f"{by('edge')} | {by('no_answer')} | {s['unavailable']} | {s['requests_per_case']} |")
    lines.append("\n**כשלים לפי סוג:**")
    for model, s in summaries.items():
        parts = ", ".join(f"{FAILURE_CLASSES.get(k, k)}: {v}" for k, v in s["failures"].items()) or "אין"
        lines.append(f"- {model}: {parts}")
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="הרצת ההערכה של סוכן דוח 1")
    parser.add_argument("--models", nargs="*", help="ברירת מחדל: LLM_MODELS מההגדרות")
    parser.add_argument("--only", nargs="*", help="רק המקרים האלה (לפי id)")
    parser.add_argument("--dry-run", action="store_true", help="בלי מודל: רק בדיקת הקובץ והתשובות הצפויות")
    parser.add_argument("--cases", type=Path, default=CASES, help="קובץ המקרים")
    parser.add_argument("--pause", type=float, default=12.0, help="שניות בין מקרים (מכסה של 15 בקשות לדקה)")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    settings.load_env()
    models = args.models or llm.models()
    if not models and not args.dry_run:
        sys.exit("אין מודלים: להגדיר LLM_MODELS ב-.env או להעביר --models")
    run(models, set(args.only) if args.only else None, args.dry_run, args.pause, args.cases)


if __name__ == "__main__":
    main()
