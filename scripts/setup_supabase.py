"""
הקמה חד-פעמית של בסיס הנתונים ב-Supabase (CLAUDE.md 4, 5).

מה הסקריפט עושה:
1. יוצר את הטבלאות לפי data/schema.sql.
2. מעתיק אליהן את הנתונים הסינתטיים מ-data/doch1.db (אם אין, יוצר אותם קודם).
3. יוצר את המשתמש agent_ro: רק SELECT על 4 הטבלאות, ושאילתה מוגבלת ל-3 שניות.
   זה החיבור היחיד שהסוכן מקבל, ולכן גם אם הסוכן "ינסה" לכתוב, בסיס הנתונים יסרב.
4. כותב את שתי הכתובות לקובץ supabase_secrets.txt **מחוץ** לתיקיית הפרויקט, להעתקה ל-Streamlit Secrets.

הרצה (במחשב, מתיקיית run):
    pip install "psycopg[binary]"
    python scripts/setup_supabase.py

הסקריפט שואל את הכתובת של Supabase. את הסיסמה הוא קורא מ-.env (SUPABASE_DB_PASSWORD=...), ואם אין שם,
שואל בהקלדה מוסתרת. הסיסמה לא מודפסת ולא נשמרת בקוד.
אם כבר יש נתונים ב-Supabase, הסקריפט עוצר. --reset מוחק ובונה מחדש (דוחות שנשמרו באפליקציה יימחקו).
"""

from __future__ import annotations

import argparse
import getpass
import os
import re
import secrets
import sqlite3
import sys
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agent.settings import load_env  # noqa: E402

TABLES = ["units", "soldiers", "daily_reports", "messages"]   # בסדר הזה בגלל המפתחות הזרים
RO_ROLE = "agent_ro"
RO_TIMEOUT = "3s"


def ro_url_from_admin(admin_url: str, ro_password: str) -> str:
    """הכתובת של agent_ro: אותו שרת, משתמש agent_ro.<project-ref> (בחיבור דרך ה-pooler של Supabase)."""
    parts = urlsplit(admin_url)
    admin_user = parts.username or ""
    project_ref = admin_user.split(".", 1)[1] if "." in admin_user else ""
    user = f"{RO_ROLE}.{project_ref}" if project_ref else RO_ROLE
    netloc = f"{quote(user, safe='.')}:{quote(ro_password, safe='')}@{parts.hostname}"
    if parts.port:
        netloc += f":{parts.port}"
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))


def with_password(url: str, password: str) -> str:
    """מכניס את הסיסמה לכתובת שהועתקה מ-Supabase, במקום כל מה שכתוב שם בין ":" ל-"@"
    ([YOUR-PASSWORD], [YOUR-DATABASE-PASSWORD] או כל כיתוב אחר שהם ישתמשו בו)."""
    parts = urlsplit(re.sub(r"^(postgres(?:ql)?://[^:/@]+):[^@]*@", r"\1@", url.strip()))
    netloc = f"{parts.username}:{quote(password, safe='')}@{parts.hostname}"
    if parts.port:
        netloc += f":{parts.port}"
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))


def clean_password(raw: str) -> str:
    """בודק שהסיסמה הגיעה שלמה: בלי תווי בקרה (הדבקה שנכשלה ב-Windows) ובלי אותיות בעברית (מקלדת בעברית)."""
    password = (raw or "").strip().strip('"').strip("'")
    if not password:
        raise ValueError("הסיסמה ריקה")
    if any(ord(c) < 32 for c in password):
        raise ValueError("בסיסמה יש תו בקרה: כנראה ההדבקה לא עבדה. לשים אותה בקובץ .env (SUPABASE_DB_PASSWORD=...)")
    if any("\u0590" <= c <= "\u05ff" for c in password):
        raise ValueError("בסיסמה יש אותיות בעברית: כנראה המקלדת הייתה בעברית")
    return password


def connect_kwargs(url: str) -> dict:
    """פרמטרי חיבור נפרדים במקום מחרוזת אחת: עמיד יותר לסיסמאות עם תווים מיוחדים."""
    parts = urlsplit(url)
    return {"host": parts.hostname, "port": parts.port or 5432, "user": unquote(parts.username or ""),
            "password": unquote(parts.password or ""), "dbname": parts.path.lstrip("/") or "postgres",
            "sslmode": "require"}


def local_rows() -> dict[str, tuple[list[str], list[tuple]]]:
    db_path = ROOT / "data" / "doch1.db"
    if not db_path.exists():
        import importlib.util
        spec = importlib.util.spec_from_file_location("generate", ROOT / "data" / "generate.py")
        generate = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(generate)
        generate.generate(db_path, ROOT / "eval" / "reference.json")
    con = sqlite3.connect(db_path)
    try:
        out = {}
        for table in TABLES:
            cur = con.execute(f"SELECT * FROM {table}")   # שם טבלה קבוע מהרשימה למעלה, לא קלט
            out[table] = ([c[0] for c in cur.description], cur.fetchall())
        return out
    finally:
        con.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="הקמת בסיס הנתונים ב-Supabase")
    parser.add_argument("--reset", action="store_true", help="למחוק את הטבלאות הקיימות ולבנות מחדש")
    args = parser.parse_args()

    try:
        import psycopg
        from psycopg import sql
    except ImportError:
        sys.exit('חסרה הספרייה psycopg. להריץ קודם:  pip install "psycopg[binary]"')

    print("ב-Supabase: Connect -> Session pooler -> להעתיק את הכתובת (מתחילה ב-postgresql://postgres.)")
    admin_template = input("הדביקי את הכתובת: ").strip()
    if not admin_template.startswith("postgresql://postgres."):
        sys.exit("הכתובת צריכה להתחיל ב-postgresql://postgres. (Session pooler). לא שיניתי כלום.")
    load_env()
    raw = os.environ.get("SUPABASE_DB_PASSWORD")
    if raw:
        print("הסיסמה נלקחה מקובץ .env (SUPABASE_DB_PASSWORD)")
    else:
        raw = getpass.getpass("סיסמת בסיס הנתונים (לא תוצג). אם ההדבקה לא עובדת, לשים אותה ב-.env: ")
    try:
        password = clean_password(raw)
    except ValueError as e:
        sys.exit(f"{e}. לא שיניתי כלום.")
    admin_url = with_password(admin_template, password)
    ro_password = secrets.token_urlsafe(24)     # סיסמה חזקה ל-agent_ro, נוצרת כאן

    data = local_rows()
    with psycopg.connect(**connect_kwargs(admin_url), prepare_threshold=None, connect_timeout=15) as con:
        existing = con.execute("SELECT to_regclass('public.units') IS NOT NULL").fetchone()[0]
        if existing and not args.reset:
            count = con.execute("SELECT COUNT(*) FROM daily_reports WHERE source = 'saved'").fetchone()[0]
            sys.exit(f"כבר יש טבלאות ב-Supabase ({count} שורות דוח שנשמרו באפליקציה). לא שיניתי כלום.\n"
                     "כדי למחוק ולבנות מחדש: python scripts/setup_supabase.py --reset")
        for table in reversed(TABLES):
            con.execute(sql.SQL("DROP TABLE IF EXISTS {} CASCADE").format(sql.Identifier(table)))
        con.execute((ROOT / "data" / "schema.sql").read_text(encoding="utf-8"))

        for table in TABLES:
            columns, rows = data[table]
            query = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
                sql.Identifier(table), sql.SQL(", ").join(map(sql.Identifier, columns)),
                sql.SQL(", ").join(sql.Placeholder() * len(columns)))
            with con.cursor() as cur:
                cur.executemany(query, rows)
            print(f"  {table}: {len(rows)} שורות")

        role_exists = con.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (RO_ROLE,)).fetchone()
        verb = "ALTER" if role_exists else "CREATE"
        con.execute(sql.SQL(verb + " ROLE {} WITH LOGIN PASSWORD {} VALID UNTIL 'infinity'").format(
            sql.Identifier(RO_ROLE), sql.Literal(ro_password)))
        con.execute(sql.SQL("ALTER ROLE {} SET statement_timeout = {}").format(
            sql.Identifier(RO_ROLE), sql.Literal(RO_TIMEOUT)))
        con.execute(sql.SQL("ALTER ROLE {} SET default_transaction_read_only = on").format(sql.Identifier(RO_ROLE)))
        con.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(sql.Identifier(RO_ROLE)))
        for table in TABLES:
            con.execute(sql.SQL("REVOKE ALL ON {} FROM {}").format(sql.Identifier(table), sql.Identifier(RO_ROLE)))
            con.execute(sql.SQL("GRANT SELECT ON {} TO {}").format(sql.Identifier(table), sql.Identifier(RO_ROLE)))
        con.commit()

    ro_url = ro_url_from_admin(admin_url, ro_password)

    # בדיקה: agent_ro קורא, ולא מצליח לכתוב
    with psycopg.connect(**connect_kwargs(ro_url), prepare_threshold=None, connect_timeout=15) as ro:
        soldiers = ro.execute("SELECT COUNT(*) FROM soldiers").fetchone()[0]
        try:
            ro.execute("DELETE FROM messages")
            write_blocked = False
        except psycopg.Error:
            write_blocked = True
            ro.rollback()
    print(f"\nבדיקה: agent_ro רואה {soldiers} חיילים. ניסיון מחיקה דרכו: {'נחסם ✓' if write_blocked else 'לא נחסם ✗'}")
    if not write_blocked:
        sys.exit("שגיאה: agent_ro הצליח לכתוב. לא להמשיך, ולבדוק את ההרשאות.")

    out = ROOT.parent / "supabase_secrets.txt"
    out.write_text(
        "# להעתיק ל-Streamlit Cloud: Manage app -> Settings -> Secrets (מתחת לשורות שכבר יש שם)\n"
        "# לא להעלות את הקובץ הזה ל-GitHub\n"
        f'DATABASE_URL = "{admin_url}"\n'
        f'DATABASE_URL_RO = "{ro_url}"\n', encoding="utf-8")
    print(f"\nהכתובות נשמרו בקובץ: {out}")
    print("הקובץ מחוץ לתיקיית הפרויקט, כדי שלא יעלה ל-GitHub בטעות.")


if __name__ == "__main__":
    main()
