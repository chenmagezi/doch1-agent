"""
הכלי build_report (CLAUDE.md 8.3): הופך את מה שהמודל חילץ לדוח מלא ובדוק.

compute_report היא פונקציה טהורה: מקבלת את המצב של אתמול ואת האזכורים, ומחזירה
סטטוסים, התראות וסיכום. בלי בסיס נתונים ובלי מודל, ולכן קל לבדוק אותה.
העטיפה שקוראת את הנתונים מבסיס הנתונים נמצאת ב-tools/db_tools.py.
"""

from __future__ import annotations

from datetime import date

from tools import rules


def _alert(code: str, **fields) -> dict:
    fields_for_text = {k: v for k, v in fields.items() if k != "soldier_id"}
    return {"code": code, **{k: v for k, v in fields.items() if k in ("soldier_id", "unit_id")},
            "message": rules.ALERT_TEXTS[code].format(**fields_for_text)}


def _merge_mentions(mentions, soldiers_by_id, alerts, unknown=frozenset()):
    """מסנן קלט לא תקין, ולכל חייל משאיר את האזכור המאוחר ביותר (6.5).
    unknown: שמות שהמודל כבר העביר ב-unknown_names. אם הוא שלח את אותו שם גם כאזכור, לא מתריעים פעמיים."""
    by_soldier: dict[str, list[dict]] = {}
    for mention in mentions:
        sid, event = mention.get("soldier_id"), mention.get("event")
        if sid not in soldiers_by_id:
            if sid not in unknown:
                alerts.append(_alert("invalid_input", detail=f"חייל לא קיים: {sid}"))
            continue
        if event not in rules.EVENTS:
            alerts.append(_alert("invalid_input", detail=f"אירוע לא מוכר: {event}"))
            continue
        by_soldier.setdefault(sid, []).append(mention)

    chosen = {}
    for sid, items in by_soldier.items():
        items = sorted(items, key=lambda x: x.get("message_order", 0))
        chosen[sid] = items[-1]
        first, last = items[0]["event"], items[-1]["event"]
        if len({i["event"] for i in items}) > 1:
            alerts.append(_alert("conflicting_reports", soldier_id=sid,
                                 name=soldiers_by_id[sid]["full_name"],
                                 first=rules.EVENTS[first], last=rules.EVENTS[last]))
    return chosen


def _soldier_alerts(s: dict, status: str, mention: dict | None, mid_rotation: bool = False) -> list[dict]:
    """התראות שתלויות במעבר של חייל אחד (סעיף 7).
    mid_rotation: יש דוח קודם ליחידה. אז חייל בלי סטטוס אתמול הוא חייל שנוסף באמצע הסבב."""
    prev, name, sid = s["yesterday_status"], s["full_name"], s["soldier_id"]
    out = []

    def add(code, **kw):
        out.append(_alert(code, soldier_id=sid, name=name, **kw))

    if prev == "shamap_closed" and status == "present":
        add("open_shamap")
    if prev is None and mid_rotation and rules.counts_as_present(status):
        add("new_soldier_present")
    if status == "abroad" and prev not in ("close_shamap", "abroad"):
        add("close_before_flight")
    if status == "returned" and prev == "abroad":
        add("check_shamap_after_abroad")
    if status == "returned" and prev == "gimelim":
        add("check_gimelim_return")
    if status == "gimelim":
        continuing = prev == "gimelim"
        days = (mention or {}).get("gimelim_days") or (s["gimelim_days_reported"] if continuing else None)
        so_far = (s["gimelim_days_so_far"] if continuing else 0) + 1
        if not continuing:
            add("gimelim_new")
        if days is None:
            add("gimelim_no_days")
        elif so_far > days:
            add("gimelim_exceeded", days=days)
    if status == "org_days":
        used = (s["org_days_used"] if prev == "org_days" else 0) + 1
        if used > rules.org_days_entitled(s["shamap_streak"]):
            add("org_days_exceeded")
    return out


def compute_report(report_date: str, previous_report_date: str | None, units: list[dict],
                   soldiers: list[dict], reported_unit_ids: set[str], mentions: list[dict],
                   all_others: dict | None = None, unknown_names: list[dict] | None = None) -> dict:
    """מחשב את הדוח של report_date. ראו CLAUDE.md 8.3 לתיאור הקלט והפלט."""
    all_others = all_others or {}
    unknown_names = unknown_names or []
    soldiers_by_id = {s["soldier_id"]: s for s in soldiers}
    unit_names = {u["unit_id"]: u["name"] for u in units}
    alerts: list[dict] = []

    if previous_report_date:
        gap = (date.fromisoformat(report_date) - date.fromisoformat(previous_report_date)).days
        if gap > 1:
            alerts.append(_alert("report_gap", date=previous_report_date))

    unknown = frozenset(item.get("name") for item in unknown_names)
    chosen = _merge_mentions(mentions, soldiers_by_id, alerts, unknown)
    # מסגרת שהמודל העביר עליה אזכורים דיווחה, גם אם ההודעה שלה לא בבסיס הנתונים אלא הודבקה בצ'אט
    reported_unit_ids = set(reported_unit_ids) | {soldiers_by_id[sid]["unit_id"] for sid in chosen}

    for unit in units:
        if unit["unit_id"] not in reported_unit_ids:
            count = sum(1 for s in soldiers if s["unit_id"] == unit["unit_id"])
            alerts.append(_alert("unit_not_reported", unit_id=unit["unit_id"], unit=unit["name"], count=count))

    rows = []
    for s in soldiers:
        sid, prev, unit_id = s["soldier_id"], s["yesterday_status"], s["unit_id"]
        mention = chosen.get(sid)
        if mention:
            event, source = mention["event"], "mentioned"
        elif unit_id in all_others and unit_id in reported_unit_ids:
            event, source = all_others[unit_id], "all_others"
        else:
            event, source = None, "missing"

        status = None
        if event is not None:
            status, known = rules.derive_status(event, prev)
            if not known or not rules.is_allowed(prev, status):
                alerts.append(_alert("invalid_transition", soldier_id=sid, name=s["full_name"],
                                     prev=rules.label(prev) if prev else "אין דוח קודם",
                                     status=rules.label(status)))
            alerts.extend(_soldier_alerts(s, status, mention, mid_rotation=previous_report_date is not None))
        elif unit_id in reported_unit_ids:
            alerts.append(_alert("soldier_missing", soldier_id=sid, name=s["full_name"]))

        rows.append({"soldier_id": sid, "full_name": s["full_name"], "unit_id": unit_id,
                     "yesterday_status": prev, "event": event, "status": status,
                     "status_label": rules.label(status), "source": source,
                     "gimelim_days": (mention or {}).get("gimelim_days")})

    for item in unknown_names:
        alerts.append(_alert("unknown_name", unit_id=item.get("unit_id"), name=item.get("name"),
                             unit=unit_names.get(item.get("unit_id"), item.get("unit_id"))))

    return {"report_date": report_date, "rows": rows, "alerts": alerts,
            "summary": _summary(rows, units),
            "valid": not any(a["code"] in ("invalid_transition", "unknown_name") for a in alerts)
                     and all(r["status"] is not None for r in rows)}


def _summary(rows: list[dict], units: list[dict]) -> dict:
    by_status: dict[str, int] = {}
    for r in rows:
        key = r["status"] or "missing"
        by_status[key] = by_status.get(key, 0) + 1
    by_unit = {}
    for u in units:
        unit_rows = [r for r in rows if r["unit_id"] == u["unit_id"]]
        by_unit[u["unit_id"]] = {"present": sum(rules.counts_as_present(r["status"]) for r in unit_rows),
                                 "total": len(unit_rows)}
    return {"by_status": by_status, "by_unit": by_unit,
            "present_total": sum(rules.counts_as_present(r["status"]) for r in rows)}
