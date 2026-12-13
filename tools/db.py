"""
חיבורים לבסיס הנתונים (CLAUDE.md 4).

שני חיבורים לאותו בסיס נתונים:
- ro_connection: קריאה בלבד. משמש רק את כלי הסוכן. האכיפה בבסיס הנתונים עצמו (mode=ro),
  ולכן גם אם קוד שגוי ינסה לכתוב דרכו, הכתיבה תיכשל.
- rw_connection: קריאה וכתיבה. משמש רק את השמירה אחרי לחיצה על "אשר".

הכתובת נקראת מ-DATABASE_URL. כרגע נתמך SQLite בלבד. המעבר ל-Postgres (Supabase) ייעשה בקובץ הזה
בלבד, בלי לגעת בכלים: כל השאילתות כתובות עם פרמטרים בשם (:name), שעובדים גם עם SQLAlchemy text().
"""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_URL = "sqlite:///data/doch1.db"
SQLITE_PREFIX = "sqlite:///"


class DatabaseUnavailable(Exception):
    """בסיס הנתונים לא נמצא או שהכתובת לא נתמכת. ההודעה מיועדת למשתמשת."""


def _sqlite_path() -> Path:
    url = os.environ.get("DATABASE_URL", DEFAULT_URL)
    if not url.startswith(SQLITE_PREFIX):
        raise DatabaseUnavailable("כתובת בסיס הנתונים לא נתמכת עדיין (רק sqlite:///)")
    path = Path(url[len(SQLITE_PREFIX):])
    path = path if path.is_absolute() else ROOT / path
    if not path.exists():
        raise DatabaseUnavailable(f"בסיס הנתונים לא נמצא ({path.name}). צריך להריץ קודם: python data/generate.py")
    return path


def _prepare(con: sqlite3.Connection) -> sqlite3.Connection:
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


@contextmanager
def ro_connection() -> Iterator[sqlite3.Connection]:
    """חיבור לקריאה בלבד. כל ניסיון כתיבה זורק sqlite3.OperationalError."""
    con = _prepare(sqlite3.connect(_sqlite_path().resolve().as_uri() + "?mode=ro", uri=True))
    try:
        yield con
    finally:
        con.close()


@contextmanager
def rw_connection() -> Iterator[sqlite3.Connection]:
    """חיבור לכתיבה, בטרנזקציה אחת: commit אם הכול הצליח, rollback אם לא."""
    con = _prepare(sqlite3.connect(_sqlite_path()))
    try:
        yield con
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()
