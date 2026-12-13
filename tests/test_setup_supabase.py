"""טסטים לחלקים של סקריפט ההקמה שלא צריכים חיבור ל-Supabase: בניית הכתובות."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import setup_supabase as s

ADMIN = "postgresql://postgres.abcref:p%40ss@aws-0-ap-southeast-1.pooler.supabase.com:5432/postgres"


def test_ro_url_uses_role_dot_project_ref_on_same_host():
    url = s.ro_url_from_admin(ADMIN, "ro/pass+1")
    assert url == ("postgresql://agent_ro.abcref:ro%2Fpass%2B1@aws-0-ap-southeast-1.pooler.supabase.com"
                   ":5432/postgres")


def test_with_password_fills_placeholder_and_escapes():
    template = "postgresql://postgres.abcref:[YOUR-PASSWORD]@aws-0-ap-southeast-1.pooler.supabase.com:5432/postgres"
    assert s.with_password(template, "p@ss") == ADMIN


def test_ro_url_never_contains_admin_password():
    assert "p%40ss" not in s.ro_url_from_admin(ADMIN, "x")


def test_with_password_accepts_any_placeholder_supabase_uses():
    # Supabase שינה את הכיתוב: [YOUR-DATABASE-PASSWORD]. הסוגריים המרובעים הפילו את urlsplit
    template = ("postgresql://postgres.abcref:[YOUR-DATABASE-PASSWORD]@aws-0-ap-southeast-1.pooler.supabase.com"
                ":5432/postgres")
    assert s.with_password(template, "p@ss") == ADMIN


def test_with_password_without_placeholder():
    template = "postgresql://postgres.abcref@aws-0-ap-southeast-1.pooler.supabase.com:5432/postgres"
    assert s.with_password(template, "p@ss") == ADMIN


import pytest  # noqa: E402


@pytest.mark.parametrize("raw, expected", [("  abc123 ", "abc123"), ('"abc"', "abc")])
def test_clean_password_strips(raw, expected):
    assert s.clean_password(raw) == expected


@pytest.mark.parametrize("raw", ["", "  ", "\x16", "ab\x16cd", "סיסמה"])
def test_clean_password_rejects_broken_paste_and_hebrew(raw):
    with pytest.raises(ValueError):
        s.clean_password(raw)


def test_connect_kwargs_splits_url_and_decodes_password():
    kw = s.connect_kwargs(ADMIN)
    assert kw == {"host": "aws-0-ap-southeast-1.pooler.supabase.com", "port": 5432, "user": "postgres.abcref",
                  "password": "p@ss", "dbname": "postgres", "sslmode": "require"}
