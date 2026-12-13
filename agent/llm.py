"""
החיבור למודל (CLAUDE.md 4, 9).

הספק, המודל והמפתח מגיעים מההגדרות בלבד (.env או Streamlit Secrets), כך שהחלפת מודל היא שינוי בהגדרה.
הלולאה לא מכירה את ספריית openai: היא מקבלת LLMReply. ככה אפשר לבדוק אותה עם כפיל, בלי מודל ובלי מכסה.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field

DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
MAX_RETRIES = 3           # ניסיונות חוזרים אחרי 429 (חריגה ממכסת הבקשות לדקה)
BASE_WAIT_SECONDS = 5     # המתנה ראשונה. כל ניסיון מכפיל: 5, 10, 20 שניות. המכסה היא 15 בקשות לדקה
TIMEOUT_SECONDS = 60
UNAVAILABLE_STATUSES = (500, 502, 503, 504)


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: str        # JSON כמחרוזת, כמו שהמודל החזיר. הלולאה מפרקת ובודקת אותו
    # שדות נוספים שהספק צירף לבקשת הכלי, וצריך להחזיר כמו שהם. ב-Gemini 3: extra_content.google.thought_signature.
    # בלעדיהם הבקשה שאחרי הרצת הכלי נכשלת ב-400 ("Function call is missing a thought_signature").
    extra: dict = field(default_factory=dict, compare=False)


@dataclass(frozen=True)
class LLMReply:
    content: str | None
    tool_calls: list[ToolCall] = field(default_factory=list)


class LLMUnavailable(Exception):
    """המודל לא זמין (503, timeout, 429 אחרי ניסיונות). לא נספר ככישלון של המודל בהערכה."""


def models() -> list[str]:
    return [m.strip() for m in os.environ.get("LLM_MODELS", "").split(",") if m.strip()]


def make_client():
    from openai import OpenAI   # מיובא כאן, כדי שהטסטים לא יצטרכו את הספרייה

    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        raise LLMUnavailable("חסר GEMINI_API_KEY בהגדרות (.env או Secrets)")
    return OpenAI(api_key=key, base_url=os.environ.get("LLM_BASE_URL", DEFAULT_BASE_URL),
                  timeout=TIMEOUT_SECONDS, max_retries=0)


def parse(response) -> LLMReply:
    message = response.choices[0].message
    calls = [ToolCall(id=c.id, name=c.function.name, arguments=c.function.arguments or "{}",
                      extra=dict(getattr(c, "model_extra", None) or {}))
             for c in (message.tool_calls or [])]
    return LLMReply(content=message.content, tool_calls=calls)


def _is_timeout(error: Exception) -> bool:
    return isinstance(error, TimeoutError) or "Timeout" in type(error).__name__


def chat(client, model: str, messages: list[dict], tools: list[dict],
         sleep: Callable[[float], None] = time.sleep) -> LLMReply:
    """בקשה אחת למודל. 429: המתנה הולכת וגדלה ומספר ניסיונות מוגבל. 503 / timeout: LLMUnavailable מיד."""
    kwargs = {"model": model, "messages": messages, "temperature": 0}
    if tools:
        kwargs["tools"] = tools
    for attempt in range(MAX_RETRIES + 1):
        try:
            return parse(client.chat.completions.create(**kwargs))
        except Exception as e:
            status = getattr(e, "status_code", None)
            if status == 429:
                if attempt < MAX_RETRIES:
                    sleep(BASE_WAIT_SECONDS * 2 ** attempt)
                    continue
                raise LLMUnavailable("חרגנו ממכסת הבקשות של המודל (429). לנסות שוב בעוד דקה") from None
            if status in UNAVAILABLE_STATUSES:
                raise LLMUnavailable(f"המודל לא זמין כרגע ({status}). לנסות שוב בעוד דקה, או לבחור מודל אחר") from None
            if _is_timeout(e):
                raise LLMUnavailable("המודל לא ענה בזמן. לנסות שוב") from None
            raise
    raise AssertionError("unreachable")


def make_caller(model: str, client=None) -> Callable[[list[dict], list[dict]], LLMReply]:
    """פונקציה שהלולאה קוראת לה: (messages, tools) -> LLMReply, עבור מודל אחד."""
    client = client or make_client()
    return lambda messages, tools: chat(client, model, messages, tools)
