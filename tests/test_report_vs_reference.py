"""בדיקה צולבת: compute_report מול התשובות הצפויות של מחולל הנתונים.

כאן מדמים מודל "מושלם" שמחלץ מכל יום את האירועים הנכונים, ובודקים שהקוד הדטרמיניסטי
מגיע לאותם סטטוסים שהמחולל קבע. המחולל ו-build_report נכתבו בנפרד, ולכן התאמה ביניהם היא ראיה,
ואי-התאמה מצביעה על באג באחד מהם או על סתירה במפרט.
"""
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

from tools.build_report import compute_report

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "data"))
import generate as gen  # noqa: E402

STATUS_TO_EVENT = {"present": "here", "leaving_home": "leaving", "home": "at_home", "returned": "back",
                   "will_report": "not_arrived"}


@pytest.fixture(scope="module")
def ref(tmp_path_factory):
    out = tmp_path_factory.mktemp("ref")
    gen.generate(out / "x.db", out / "x.json")
    import json
    return json.loads((out / "x.json").read_text(encoding="utf-8"))


def _history_fields(truth, days, idx, sid):
    """המצב של חייל עד אתמול (כולל), כפי ש-get_unit יחשב אותו מבסיס הנתונים."""
    prev_status, prev_gim = truth[days[idx - 1]][sid]
    streak = 0
    for d in reversed(days[:idx]):
        if truth[d][sid][0] in ("shamap_closed", "will_report"):
            break
        streak += 1
    org_used = 0
    for d in reversed(days[:idx]):
        if truth[d][sid][0] != "org_days":
            break
        org_used += 1
    gim_so_far = 0
    for d in reversed(days[:idx]):
        if truth[d][sid][0] != "gimelim":
            break
        gim_so_far += 1
    return {"yesterday_status": prev_status, "shamap_streak": streak, "org_days_used": org_used,
            "gimelim_days_reported": prev_gim, "gimelim_days_so_far": gim_so_far}


def test_generated_days_match_reference(ref):
    soldiers_meta = {}
    rng_soldiers = gen.build_soldiers(__import__("random").Random(gen.SEED))
    for s in rng_soldiers:
        soldiers_meta[s["soldier_id"]] = s
    units = [{"unit_id": u[0], "name": u[1]} for u in gen.UNITS]
    truth = ref["truth"]
    days = sorted(truth)

    for idx, day in enumerate(days):
        if day not in ref["days"]:
            continue
        expected = ref["days"][day]["expected_status"]
        anomalies = ref["days"][day]["anomalies"]
        missing_units = {a["unit_id"] for a in anomalies if a["code"] == "unit_not_reported"}
        missing_soldiers = {a["soldier_id"] for a in anomalies if a["code"] == "soldier_missing"}
        invalid_back = {a["soldier_id"] for a in anomalies if a["code"] == "invalid_transition"}
        corrected = {a["soldier_id"] for a in anomalies if a["code"] == "conflicting_reports"}

        soldiers, mentions = [], []
        for sid, meta in soldiers_meta.items():
            soldiers.append({"soldier_id": sid, "full_name": meta["full_name"], "unit_id": meta["unit_id"],
                             **_history_fields(truth, days, idx, sid)})
            if meta["unit_id"] in missing_units or sid in missing_soldiers:
                continue
            status, gim = truth[day][sid]
            event = "back" if sid in invalid_back else STATUS_TO_EVENT.get(status, status)
            mention = {"soldier_id": sid, "event": event, "message_order": 2}
            prev_status = truth[days[idx - 1]][sid][0]
            if gim and prev_status != "gimelim":
                mention["gimelim_days"] = gim
            if sid in corrected:
                mentions.append({"soldier_id": sid, "event": "at_home", "message_order": 1})
            mentions.append(mention)

        reported = {u["unit_id"] for u in units} - missing_units
        prev_date = (date.fromisoformat(day) - timedelta(days=1)).isoformat()
        rep = compute_report(day, prev_date, units, soldiers, reported, mentions)
        got = {r["soldier_id"]: r["status"] for r in rep["rows"]}
        diff = {sid: (expected[sid], got[sid]) for sid in expected if expected[sid] != got[sid]}
        assert not diff, f"{day}: (צפוי, התקבל) {diff}"

        got_codes = {a["code"] for a in rep["alerts"]}
        for code in ("unit_not_reported", "soldier_missing", "invalid_transition", "conflicting_reports"):
            if any(a["code"] == code for a in anomalies):
                assert code in got_codes, f"{day}: חסרה התראה {code}"
