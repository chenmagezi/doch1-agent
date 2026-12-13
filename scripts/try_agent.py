"""
הרצה ידנית של הסוכן מול Gemini, מהטרמינל. לבדיקה לפני שיש ממשק.

    python data/generate.py
    python scripts/try_agent.py
    python scripts/try_agent.py "כמה נוכחים יש בפלוגה ב ב-2026-11-06?"

המפתח נקרא מקובץ .env (בתיקייה הזו או בתיקייה שמעליה). המפתח לא מודפס לעולם.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agent import llm, loop  # noqa: E402

DEFAULT_QUESTION = "תכיני לי את דוח 1 לתאריך 2026-11-05"


def load_env() -> None:
    """קורא KEY=VALUE מ-.env בלי ספרייה חיצונית. לא דורס משתנים שכבר מוגדרים."""
    for folder in (ROOT, ROOT.parent):
        path = folder / ".env"
        if path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                key, sep, value = line.partition("=")
                if sep and not line.lstrip().startswith("#"):
                    os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
            return


def short(value, limit=300) -> str:
    text = json.dumps(value, ensure_ascii=False)
    return text if len(text) <= limit else text[:limit] + " ..."


def main() -> None:
    # ב-Windows ההדפסה לקובץ (> result.txt) יוצאת בקידוד ישן ו-Notepad מציג סימני שאלה. UTF-8 פותר את זה
    sys.stdout.reconfigure(encoding="utf-8")
    load_env()
    os.environ.setdefault("LLM_MODELS", "gemini-3.5-flash-lite")
    question = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_QUESTION
    model = llm.models()[0]
    print(f"מודל: {model}\nשאלה: {question}\n")

    res = loop.run_agent(question, llm.make_caller(model))
    for i, step in enumerate(res["steps"], 1):
        print(f"[{i}] {step['tool']}({short(step['arguments'], 150)})")
        print(f"    -> {short(step['result'])}")
    print()
    if res["error"]:
        print(("לא זמין: " if res["unavailable"] else "שגיאה: ") + res["error"])
    else:
        print(res["answer"])
    if res["pending_save"]:
        print(f"\n(ממתין לאישור שמירה של {len(res['pending_save']['rows'] or [])} שורות. בממשק יהיה כפתור)")
    print(f"\nבקשות למודל: {res['requests']}")


if __name__ == "__main__":
    main()
