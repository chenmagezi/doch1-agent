"""טעינת ההגדרות: .env במחשב, או Secrets ב-Streamlit Cloud. המפתח לא מודפס ולא נשמר בקוד."""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_env(folders: tuple[Path, ...] = (ROOT, ROOT.parent)) -> None:
    """קורא KEY=VALUE מקובץ .env הראשון שנמצא. לא דורס משתנים שכבר מוגדרים."""
    for folder in folders:
        path = folder / ".env"
        if path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                key, sep, value = line.partition("=")
                if sep and not line.lstrip().startswith("#") and key.strip():
                    os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
            return


def load_secrets(secrets: Mapping) -> None:
    """מעתיק ערכים פשוטים מ-st.secrets למשתני סביבה (Streamlit Cloud)."""
    for key, value in secrets.items():
        if isinstance(value, str | int | float):
            os.environ.setdefault(key, str(value))
