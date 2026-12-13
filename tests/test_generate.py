"""טסטים למחולל הנתונים: דטרמיניסטי, עומד בכללי המעבר, ומכיל את כל מקרי הקצה."""
import json
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "data"))
import generate as gen  # noqa: E402


@pytest.fixture(scope="module")
def generated(tmp_path_factory):
    out = tmp_path_factory.mktemp("gen")
    gen.generate(out / "a.db", out / "a.json")
    gen.generate(out / "b.db", out / "b.json")
    ref = json.loads((out / "a.json").read_text(encoding="utf-8"))
    return out, ref


def test_same_seed_same_output(generated):
    out, _ = generated
    assert (out / "a.json").read_text(encoding="utf-8") == (out / "b.json").read_text(encoding="utf-8")


def test_truth_follows_transition_table(generated):
    _, ref = generated
    days = sorted(ref["truth"])
    for prev_day, day in zip([None, *days[:-1]], days, strict=True):
        for sid, (status, _) in ref["truth"][day].items():
            prev = ref["truth"][prev_day][sid][0] if prev_day else None
            assert gen.is_allowed(prev, status), f"{day} {sid}: {prev} -> {status}"


@pytest.mark.parametrize("name", sorted(gen.SCRIPTS))
def test_every_script_is_valid(name):
    prev = None
    for d in range(1, gen.NUM_DAYS + 1):
        status, _ = gen._norm(gen.SCRIPTS[name][d])
        assert gen.is_allowed(prev, status), f"{name} day {d}: {prev} -> {status}"
        prev = status


def test_all_planned_anomalies_present(generated):
    _, ref = generated
    codes = {a["code"] for day in ref["days"].values() for a in day["anomalies"]}
    assert codes == {"unit_not_reported", "soldier_missing", "unknown_name", "conflicting_reports",
                     "invalid_transition", "ambiguous_name", "stale_header"}


def test_unit_not_reported_has_no_message_and_null_status(generated):
    out, ref = generated
    con = sqlite3.connect(out / "a.db")
    n = con.execute("SELECT COUNT(*) FROM messages WHERE report_date = '2026-11-05' AND unit_id = 'U4'").fetchone()[0]
    u4 = [r[0] for r in con.execute("SELECT soldier_id FROM soldiers WHERE unit_id = 'U4'")]
    con.close()
    assert n == 0
    assert all(ref["days"]["2026-11-05"]["expected_status"][sid] is None for sid in u4)


def test_history_only_for_history_days(generated):
    out, _ = generated
    con = sqlite3.connect(out / "a.db")
    dates = [r[0] for r in con.execute("SELECT DISTINCT report_date FROM daily_reports ORDER BY 1")]
    con.close()
    assert dates == ["2026-11-01", "2026-11-02", "2026-11-03", "2026-11-04"]


def test_two_soldiers_named_yossi_in_same_unit(generated):
    out, _ = generated
    con = sqlite3.connect(out / "a.db")
    n = con.execute("SELECT COUNT(*) FROM soldiers WHERE unit_id = 'U1' AND full_name LIKE 'יוסי %'").fetchone()[0]
    con.close()
    assert n == 2


def test_database_rejects_invalid_status(generated):
    out, _ = generated
    con = sqlite3.connect(out / "a.db")
    with pytest.raises(sqlite3.IntegrityError):
        con.execute("INSERT INTO daily_reports VALUES ('2026-12-01', 'S001', 'vacation', NULL, NULL, 'saved', 'x')")
    con.close()


def test_org_days_entitlement_boundaries():
    assert [gen.org_days_entitled(n) for n in (0, 6, 7, 13, 14, 20, 21, 40)] == [0, 0, 1, 1, 2, 2, 3, 3]
