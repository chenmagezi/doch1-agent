"""
חיבורים לבסיס הנתונים (CLAUDE.md 4).

שני חיבורים לאותו בסיס נתונים:
- ro_connection: קריאה בלבד. משמש רק את כלי הסוכן. האכיפה בבסיס הנתונים עצמו, ולכן גם קוד שגוי לא יכול לכתוב דרכו:
  ב-SQLite הקובץ נפתח עם mode=ro. ב-Postgres (Supabase) מתחברים כמשתמש agent_ro, שיש לו רק SELECT,
  והחיבור עצמו מוגדר לקריאה בלבד.
- rw_connection: קריאה וכתיבה, בטרנזקציה אחת. משמש רק את השמירה אחרי לחיצה על "אשר".

הכתובת נקראת מ-DATABASE_URL (ו-DATABASE_URL_RO ל-Postgres):
  sqlite:///data/doch1.db                    -> פיתוח, טסטים והערכה
  postgresql://...supabase.com:5432/postgres -> האפליקציה בענן

הכלים לא יודעים מול איזה בסיס נתונים הם עובדים: הם מקבלים Conn עם all / one / value / many,
וכל השאילתות כתובות עם פרמטרים בשם (:name) ב-SQL שמתאים לשניהם.
"""

from __future__ import annotations

import os
import re
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_URL = "sqlite:///data/doch1.db"
SQLITE_PREFIX = "sqlite:///"
POSTGRES_PREFIXES = ("postgresql://", "postgres://")
STATEMENT_TIMEOUT_MS = 3000    # שאילתה של הסוכן לא תרוץ יותר מ-3 שניות (מפגש 7)

_NAMED_PARAM = re.compile(r"(?<!:):([A-Za-z_]\w*)")


class DatabaseUnavailable(Exception):
    """בסיס הנתונים לא נמצא או שהכתובת לא נתמכת. ההודעה מיועדת למשתמשת."""


def _db_errors() -> tuple[type[Exception], ...]:
    errors: list[type[Exception]] = [sqlite3.Error]
    try:
        import psycopg
        errors.append(psycopg.Error)
    except ImportError:
        pass
    return tuple(errors)


DB_ERRORS = _db_errors()


def to_pyformat(sql: str) -> str:
    """:name -> %(name)s, הפורמט של psycopg. לא נוגע ב-:: (המרת טיפוס ב-Postgres)."""
    return _NAMED_PARAM.sub(r"%(\1)s", sql.replace("%", "%%"))


class Conn:
    """עטיפה דקה: אותו ממשק ל-SQLite ול-Postgres. שורות חוזרות כ-dict."""

    def __init__(self, raw, kind: str):
        self.raw, self.kind = raw, kind

    def _sql(self, sql: str) -> str:
        return to_pyformat(sql) if self.kind == "postgres" else sql

    def all(self, sql: str, params: dict | None = None) -> list[dict]:
        cur = self.raw.execute(self._sql(sql), params or {})
        return [dict(r) for r in cur.fetchall()]

    def one(self, sql: str, params: dict | None = None) -> dict | None:
        rows = self.all(sql, params)
        return rows[0] if rows else None

    def value(self, sql: str, params: dict | None = None):
        row = self.one(sql, params)
        return next(iter(row.values())) if row else None

    def many(self, sql: str, seq: list[dict]) -> None:
        cur = self.raw.cursor()
        cur.executemany(self._sql(sql), seq)


# ---------------------------------------------------------------------------
# SQLite
# ---------------------------------------------------------------------------
def _sqlite_path(url: str) -> Path:
    path = Path(url[len(SQLITE_PREFIX):])
    path = path if path.is_absolute() else ROOT / path
    if not path.exists():
        raise DatabaseUnavailable(f"בסיס הנתונים לא נמצא ({path.name}). צריך להריץ קודם: python data/generate.py")
    return path


def _sqlite(url: str, read_only: bool):
    path = _sqlite_path(url)
    raw = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True) if read_only else sqlite3.connect(path)
    raw.row_factory = sqlite3.Row
    raw.execute("PRAGMA foreign_keys = ON")
    return Conn(raw, "sqlite")


# ---------------------------------------------------------------------------
# Postgres (Supabase)
# ---------------------------------------------------------------------------
def postgres_params(url: str, env_name: str) -> dict:
    """פירוק הכתובת לפרמטרים נפרדים, עם בדיקה שהיא שלמה. השגיאה מציינת מה חסר, בלי להציג את הסיסמה."""
    url = (url or "").strip().strip('"').strip("'")
    parts = urlsplit(url)
    host = (parts.hostname or "").strip(".")
    problems = []
    if parts.scheme not in ("postgresql", "postgres"):
        problems.append("לא מתחילה ב-postgresql://")
    if not host or ".." in host or any(len(label) > 63 for label in host.split(".")):
        problems.append(f"שם השרת לא תקין ({host or 'ריק'})")
    if not parts.username:
        problems.append("חסר שם משתמש")
    if not parts.password:
        problems.append("חסרה סיסמה")
    if problems:
        raise DatabaseUnavailable(f"הכתובת ב-{env_name} לא תקינה: " + ", ".join(problems)
                                  + ". להעתיק שוב מ-supabase_secrets.txt")
    return {"host": host, "port": parts.port or 5432, "user": unquote(parts.username),
            "password": unquote(parts.password), "dbname": parts.path.lstrip("/") or "postgres",
            "sslmode": "require"}


def _postgres(url: str, read_only: bool, env_name: str):
    try:
        import psycopg
        from psycopg.rows import dict_row
    except ImportError:
        raise DatabaseUnavailable("חסרה הספרייה psycopg. להתקין: pip install \"psycopg[binary]\"") from None
    try:
        # prepare_threshold=None: בלי prepared statements, כי ה-pooler של Supabase לא תמיד תומך בהם
        raw = psycopg.connect(**postgres_params(url, env_name), row_factory=dict_row, prepare_threshold=None,
                              connect_timeout=10)
    except (psycopg.OperationalError, UnicodeError) as e:
        raise DatabaseUnavailable(f"אין חיבור לבסיס הנתונים בענן: {str(e).splitlines()[0]}") from None
    if read_only:
        raw.read_only = True     # חייב לפני כל פקודה: psycopg לא מאפשר לשנות את זה באמצע טרנזקציה
        raw.execute(f"SET statement_timeout = {STATEMENT_TIMEOUT_MS}")   # קבוע בקוד, לא קלט
    return Conn(raw, "postgres")


def _connect(read_only: bool) -> Conn:
    url = os.environ.get("DATABASE_URL", DEFAULT_URL).strip().strip('"').strip("'")
    if url.startswith(SQLITE_PREFIX):
        return _sqlite(url, read_only)
    if url.startswith(POSTGRES_PREFIXES):
        if read_only:
            ro_url = os.environ.get("DATABASE_URL_RO")
            if not ro_url:
                raise DatabaseUnavailable("חסר DATABASE_URL_RO (חיבור לקריאה בלבד) בהגדרות")
            return _postgres(ro_url, read_only=True, env_name="DATABASE_URL_RO")
        return _postgres(url, read_only=False, env_name="DATABASE_URL")
    raise DatabaseUnavailable("כתובת בסיס הנתונים לא נתמכת (sqlite:/// או postgresql://)")


@contextmanager
def ro_connection() -> Iterator[Conn]:
    """חיבור לקריאה בלבד. כל ניסיון כתיבה נכשל בבסיס הנתונים עצמו."""
    con = _connect(read_only=True)
    try:
        yield con
    finally:
        con.raw.rollback()
        con.raw.close()


@contextmanager
def rw_connection() -> Iterator[Conn]:
    """חיבור לכתיבה, בטרנזקציה אחת: commit אם הכול הצליח, rollback אם לא."""
    con = _connect(read_only=False)
    try:
        yield con
        con.raw.commit()
    except BaseException:
        con.raw.rollback()
        raise
    finally:
        con.raw.close()
