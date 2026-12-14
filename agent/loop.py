"""
לולאת הסוכן (CLAUDE.md 9): המודל מבקש כלי, הקוד מריץ אותו ומחזיר את התוצאה, עד שהמודל עונה.

- לכל היותר MAX_STEPS בקשות למודל. הגעה למגבלה היא שגיאה מפורשת, לא תשובה ריקה.
- כלי שנכשל מחזיר {"error": ...} כתוצאה, והמודל ממשיך ממנה. שום חריגה בכלי לא עוצרת את הלולאה.
- save_daily_report לא רץ כאן אף פעם: הלולאה עוצרת ומחזירה pending_save, והממשק שומר אחרי "אשר".
"""

from __future__ import annotations

import json
from collections.abc import Callable

from agent.llm import LLMReply, LLMUnavailable, ToolCall
from agent.prompts import build_system_prompt
from tools import db_tools, registry

MAX_STEPS = 8
PENDING_ANSWER = "הדוח מוכן לשמירה וממתין לאישור שלך. אפשר לבדוק ולתקן את הטבלה, ואז ללחוץ \"אשר ושמור\"."
PENDING_TOOL_RESULT = {"status": "ממתין לאישור המשתמשת בממשק. השמירה תתבצע רק אחרי שתאשר."}


def _assistant_message(reply: LLMReply) -> dict:
    return {"role": "assistant", "content": reply.content,
            "tool_calls": [{"id": c.id, "type": "function",
                            "function": {"name": c.name, "arguments": c.arguments}, **c.extra}
                           for c in reply.tool_calls]}


def _parse_arguments(call: ToolCall) -> tuple[dict | None, dict | None]:
    """(ארגומנטים, שגיאה). בודק JSON, ושהשמות תואמים להגדרת הכלי שנשלחה למודל."""
    try:
        args = json.loads(call.arguments or "{}")
    except json.JSONDecodeError:
        return None, {"error": f"הארגומנטים ל-{call.name} אינם JSON תקין"}
    if not isinstance(args, dict):
        return None, {"error": f"הארגומנטים ל-{call.name} צריכים להיות אובייקט"}
    schema = registry.SCHEMA_BY_NAME.get(call.name)
    if schema:
        unknown = set(args) - set(schema["properties"])
        missing = set(schema.get("required", [])) - set(args)
        if unknown or missing:
            return args, {"error": f"ארגומנטים לא תקינים ל-{call.name}: "
                                   f"לא מוכרים {sorted(unknown)}, חסרים {sorted(missing)}"}
    return args, None


def _run_tool(call: ToolCall) -> tuple[dict | str, dict]:
    """מריץ כלי אחד. מחזיר (הארגומנטים לרישום, התוצאה). אף פעם לא זורק."""
    fn = registry.RUNNABLE.get(call.name)
    if fn is None:
        return call.arguments, {"error": f"הכלי {call.name} לא קיים. הכלים הזמינים: "
                                         f"{', '.join(sorted(registry.SCHEMA_BY_NAME))}"}
    args, error = _parse_arguments(call)
    if error:
        return args if args is not None else call.arguments, error
    try:
        return args, fn(**args)
    except Exception as e:   # כלי לא אמור לזרוק, אבל באג בכלי לא יפיל את הלולאה
        return args, {"error": f"שגיאה בכלי {call.name} ({type(e).__name__}). לדווח למשתמשת"}


def default_system_prompt(today: str | None = None) -> str:
    """ההנחיות עם המסגרות מבסיס הנתונים ועם התאריך של היום. אם בסיס הנתונים לא זמין, בלי הרשימה."""
    return build_system_prompt(db_tools.list_units().get("units"), today)


def run_agent(user_message: str, llm_call: Callable[[list[dict], list[dict]], LLMReply],
              history: list[dict] | None = None, max_steps: int = MAX_STEPS,
              system_prompt: str | None = None, today: str | None = None) -> dict:
    """
    מריץ סבב אחד של שיחה.
    llm_call: (messages, tools) -> LLMReply. באפליקציה: agent.llm.make_caller(model). בטסטים: כפיל.
    מחזיר: answer, error, unavailable, pending_save, steps (לממשק), requests (לתקציב), messages (להמשך השיחה).
    """
    system_prompt = system_prompt or default_system_prompt(today)
    convo = [*(history or []), {"role": "user", "content": user_message}]
    steps: list[dict] = []
    requests = 0

    def result(answer=None, error=None, unavailable=False, pending_save=None):
        return {"answer": answer, "error": error, "unavailable": unavailable, "pending_save": pending_save,
                "steps": steps, "requests": requests, "messages": convo}

    for _ in range(max_steps):
        requests += 1
        try:
            reply = llm_call([{"role": "system", "content": system_prompt}, *convo], registry.TOOL_SCHEMAS)
        except LLMUnavailable as e:
            return result(error=str(e), unavailable=True)
        except Exception as e:   # למשל 400 מהספק: הודעה ברורה במקום traceback
            return result(error=f"שגיאה מהמודל ({type(e).__name__}): {e}")

        if not reply.tool_calls:
            convo.append({"role": "assistant", "content": reply.content or ""})
            return result(answer=reply.content or "")

        convo.append(_assistant_message(reply))
        pending = None
        for call in reply.tool_calls:
            if call.name == registry.SAVE_TOOL:
                args, error = _parse_arguments(call)
                outcome = error or PENDING_TOOL_RESULT
                if not error:
                    # force לא עובר: אישור למרות התראות מגיע רק מכפתור בממשק
                    pending = {"report_date": args.get("report_date"), "rows": args.get("rows")}
                logged_args = args if args is not None else call.arguments
            else:
                logged_args, outcome = _run_tool(call)
            steps.append({"tool": call.name, "arguments": logged_args, "result": outcome})
            convo.append({"role": "tool", "tool_call_id": call.id,
                          "content": json.dumps(outcome, ensure_ascii=False)})
        if pending:
            convo.append({"role": "assistant", "content": PENDING_ANSWER})
            return result(answer=PENDING_ANSWER, pending_save=pending)

    return result(error=f"הסוכן לא סיים אחרי {max_steps} צעדים. לנסות לפצל את הבקשה, או לנסות שוב.")
