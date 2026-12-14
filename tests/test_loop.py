"""טסטים ללולאת הסוכן ולחיבור למודל (CLAUDE.md 9), בלי מודל אמיתי.

FakeLLM מחזיר תשובות קבועות מראש, כך שאפשר לבדוק עצירה, מגבלת צעדים, שגיאות כלי והמתנה לאישור
בלי מכסה ובלי אקראיות. הכלים מוחלפים בפונקציות מזויפות שרושמות מי נקרא ועם מה.
"""
import json

import pytest

from agent import llm, loop
from agent.llm import LLMReply, LLMUnavailable, ToolCall
from tools import registry


# ---------------------------------------------------------------- כפילים
class FakeLLM:
    def __init__(self, replies):
        self.replies = list(replies)
        self.seen = []          # ההודעות שנשלחו בכל קריאה (עותק)

    def __call__(self, messages, tools):
        self.seen.append([dict(m) for m in messages])
        self.tools = tools
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def call(name, args, cid="c1"):
    return ToolCall(id=cid, name=name, arguments=args if isinstance(args, str) else json.dumps(args))


def asks(*calls):
    return LLMReply(content=None, tool_calls=list(calls))


def says(text):
    return LLMReply(content=text, tool_calls=[])


@pytest.fixture
def fake_tools(monkeypatch):
    log = []

    def make(name, result):
        def fn(**kwargs):
            log.append((name, kwargs))
            return result
        return fn

    def boom(**kwargs):
        raise KeyError("bug")   # סוג חריגה רגיל, לא מיוחד: הלולאה צריכה לתפוס כל חריגה

    monkeypatch.setattr(registry, "RUNNABLE", {
        "get_unit": make("get_unit", {"soldiers": []}),
        "lookup_soldier": make("lookup_soldier", {"match": {"soldier_id": "S1"}}),
        "build_report": make("build_report", {"rows": [], "alerts": [], "valid": True}),
        "explode": boom,
    })
    return log


# ---------------------------------------------------------------- הלולאה
def test_answer_without_tools_stops_after_one_request(fake_tools):
    fake = FakeLLM([says("שלום")])
    res = loop.run_agent("היי", fake)
    assert res["answer"] == "שלום"
    assert res["error"] is None
    assert res["requests"] == 1
    assert fake_tools == []


def test_first_request_has_system_prompt_user_message_and_all_tools(fake_tools):
    fake = FakeLLM([says("ok")])
    loop.run_agent("מה המצב?", fake)
    first = fake.seen[0]
    assert first[0]["role"] == "system"
    assert first[-1] == {"role": "user", "content": "מה המצב?"}
    assert {t["function"]["name"] for t in fake.tools} == {
        "get_unit", "lookup_soldier", "build_report", "set_status", "save_daily_report"}


def test_tool_result_is_sent_back_as_tool_message(fake_tools):
    fake = FakeLLM([asks(call("get_unit", {"unit_id": "U1", "report_date": "2026-11-05"})), says("סיימתי")])
    res = loop.run_agent("דוח", fake)
    assert fake_tools == [("get_unit", {"unit_id": "U1", "report_date": "2026-11-05"})]
    second = fake.seen[1]
    assert second[-2]["role"] == "assistant" and second[-2]["tool_calls"][0]["id"] == "c1"
    assert second[-1]["role"] == "tool" and second[-1]["tool_call_id"] == "c1"
    assert json.loads(second[-1]["content"]) == {"soldiers": []}
    assert res["answer"] == "סיימתי"
    assert res["requests"] == 2


def test_every_step_is_logged_for_the_ui(fake_tools):
    fake = FakeLLM([asks(call("lookup_soldier", {"name": "דנה"})), says("ok")])
    steps = loop.run_agent("מי זו דנה", fake)["steps"]
    assert steps == [{"tool": "lookup_soldier", "arguments": {"name": "דנה"},
                      "result": {"match": {"soldier_id": "S1"}}}]


def test_several_tool_calls_in_one_reply_all_run_in_order(fake_tools):
    fake = FakeLLM([asks(call("get_unit", {"unit_id": "U1", "report_date": "2026-11-05"}, "a"),
                         call("get_unit", {"unit_id": "U2", "report_date": "2026-11-05"}, "b")),
                    says("ok")])
    loop.run_agent("דוח", fake)
    assert [kw["unit_id"] for _, kw in fake_tools] == ["U1", "U2"]
    assert [m["tool_call_id"] for m in fake.seen[1] if m["role"] == "tool"] == ["a", "b"]


@pytest.mark.parametrize("bad_call, error_part", [
    (call("drop_table", {}), "לא קיים"),                    # כלי שלא קיים (גם לא כלי SQL)
    (call("get_unit", "{not json"), "JSON"),                # ארגומנטים שבורים
    (call("get_unit", {"wrong": 1}), "ארגומנטים"),          # שם פרמטר לא נכון
    (call("explode", {}), "שגיאה בכלי"),                    # חריגה בתוך הכלי
])
def test_tool_errors_become_results_and_the_loop_continues(fake_tools, bad_call, error_part):
    fake = FakeLLM([asks(bad_call), says("התאוששתי")])
    res = loop.run_agent("x", fake)
    tool_msg = fake.seen[1][-1]
    assert error_part in json.loads(tool_msg["content"])["error"]
    assert res["answer"] == "התאוששתי"
    assert res["error"] is None


def test_step_limit_is_an_explicit_error_not_an_empty_answer(fake_tools):
    fake = FakeLLM([asks(call("lookup_soldier", {"name": "דנה"}, f"c{i}")) for i in range(loop.MAX_STEPS)])
    res = loop.run_agent("x", fake)
    assert res["answer"] is None
    assert "הסוכן לא סיים" in res["error"]
    assert res["requests"] == loop.MAX_STEPS == 8


def test_save_is_never_executed_by_the_loop(fake_tools, monkeypatch):
    executed = []
    monkeypatch.setattr("tools.db_tools.save_daily_report", lambda *a, **k: executed.append(1))
    rows = [{"soldier_id": "S1", "status": "present"}]
    fake = FakeLLM([asks(call("save_daily_report", {"report_date": "2026-11-05", "rows": rows}))])
    res = loop.run_agent("שמור", fake)
    assert executed == []
    assert fake_tools == []
    assert res["pending_save"] == {"report_date": "2026-11-05", "rows": rows}
    assert res["requests"] == 1                     # עוצרים ומחכים לאישור, בלי לשלוח שוב למודל
    assert "אישור" in res["answer"]


def test_save_request_with_force_from_the_model_is_refused(fake_tools):
    # force מגיע רק מכפתור בממשק. אם המודל מנסה לשלוח אותו, חוזרת אליו שגיאה ושום דבר לא ממתין לשמירה
    args = {"report_date": "2026-11-05", "rows": [], "force": True}
    fake = FakeLLM([asks(call("save_daily_report", args)), says("בסדר")])
    res = loop.run_agent("שמור בכוח", fake)
    assert res["pending_save"] is None
    assert "force" in json.loads(fake.seen[1][-1]["content"])["error"]


def test_unavailable_model_gives_clear_message_without_traceback(fake_tools):
    res = loop.run_agent("x", FakeLLM([LLMUnavailable("השירות עמוס (503)")]))
    assert res["answer"] is None
    assert res["error"] == "השירות עמוס (503)"
    assert res["unavailable"] is True


def test_history_is_kept_between_turns(fake_tools):
    history = [{"role": "user", "content": "קודם"}, {"role": "assistant", "content": "תשובה קודמת"}]
    fake = FakeLLM([says("ok")])
    loop.run_agent("עכשיו", fake, history=history)
    assert fake.seen[0][1:] == [*history, {"role": "user", "content": "עכשיו"}]


def test_run_returns_messages_for_next_turn_without_system_prompt(fake_tools):
    res = loop.run_agent("שאלה", FakeLLM([says("תשובה")]))
    assert res["messages"] == [{"role": "user", "content": "שאלה"}, {"role": "assistant", "content": "תשובה"}]


# ---------------------------------------------------------------- llm: המרה והמתנה ל-429
class Obj:
    def __init__(self, **kw):
        self.__dict__.update(kw)


def sdk_response(content=None, calls=()):
    tool_calls = [Obj(id=i, function=Obj(name=n, arguments=a)) for i, n, a in calls] or None
    return Obj(choices=[Obj(message=Obj(content=content, tool_calls=tool_calls))])


class StatusError(Exception):
    def __init__(self, status_code):
        super().__init__(f"status {status_code}")
        self.status_code = status_code


def fake_client(*outcomes):
    outcomes = list(outcomes)
    calls = []

    def create(**kwargs):
        calls.append(kwargs)
        o = outcomes.pop(0)
        if isinstance(o, Exception):
            raise o
        return o

    client = Obj(chat=Obj(completions=Obj(create=create)))
    return client, calls


def test_parse_reply_with_tool_calls():
    reply = llm.parse(sdk_response(calls=[("x1", "get_unit", '{"unit_id": "U1"}')]))
    assert reply == LLMReply(content=None, tool_calls=[ToolCall("x1", "get_unit", '{"unit_id": "U1"}')])


def test_parse_plain_answer():
    assert llm.parse(sdk_response("שלום")) == LLMReply(content="שלום", tool_calls=[])


def test_429_waits_longer_each_time_then_succeeds():
    client, calls = fake_client(StatusError(429), StatusError(429), sdk_response("ok"))
    waits = []
    reply = llm.chat(client, "m", [], [], sleep=waits.append)
    assert reply.content == "ok"
    assert len(calls) == 3
    assert waits == sorted(waits) and waits[0] < waits[1]


def test_429_gives_up_after_limited_retries():
    client, calls = fake_client(*[StatusError(429)] * (llm.MAX_RETRIES + 1))
    with pytest.raises(LLMUnavailable, match="429"):
        llm.chat(client, "m", [], [], sleep=lambda s: None)
    assert len(calls) == llm.MAX_RETRIES + 1


@pytest.mark.parametrize("error, text", [(StatusError(503), "503"), (TimeoutError(), "זמן")])
def test_503_and_timeout_become_unavailable_without_retry_loop(error, text):
    client, calls = fake_client(error)
    with pytest.raises(LLMUnavailable, match=text):
        llm.chat(client, "m", [], [], sleep=lambda s: None)
    assert len(calls) == 1


def test_other_errors_are_not_hidden():
    client, _ = fake_client(StatusError(400))
    with pytest.raises(StatusError):
        llm.chat(client, "m", [], [], sleep=lambda s: None)


def test_settings_come_from_environment(monkeypatch):
    monkeypatch.setenv("LLM_MODELS", " gemini-a , gemini-b ")
    assert llm.models() == ["gemini-a", "gemini-b"]


# ---------------------------------------------------------------- registry
def test_registry_schemas_match_the_real_functions():
    import inspect

    from tools import db_tools
    for schema in registry.TOOL_SCHEMAS:
        fn = schema["function"]
        params = inspect.signature(getattr(db_tools, fn["name"])).parameters
        assert set(fn["parameters"]["properties"]) <= set(params), fn["name"]
        assert set(fn["parameters"].get("required", [])) <= set(fn["parameters"]["properties"])


def test_save_is_not_runnable_by_the_loop():
    assert "save_daily_report" not in registry.RUNNABLE
    assert "save_daily_report" in {t["function"]["name"] for t in registry.TOOL_SCHEMAS}


def test_save_schema_has_no_force():
    save = next(t for t in registry.TOOL_SCHEMAS if t["function"]["name"] == "save_daily_report")
    assert "force" not in save["function"]["parameters"]["properties"]


def test_build_report_schema_lists_exactly_the_allowed_events():
    from tools import rules
    build = next(t for t in registry.TOOL_SCHEMAS if t["function"]["name"] == "build_report")
    item = build["function"]["parameters"]["properties"]["mentions"]["items"]
    assert set(item["properties"]["event"]["enum"]) == set(rules.EVENTS)


# ---------------------------------------------------------------- רשימת המסגרות בהנחיות
def test_system_prompt_lists_units_and_says_report_covers_all():
    from agent.prompts import build_system_prompt
    prompt = build_system_prompt([{"unit_id": "U1", "name": "פלוגה א"}, {"unit_id": "U2", "name": "פלוגה ב"}])
    assert "- U1: פלוגה א" in prompt and "- U2: פלוגה ב" in prompt
    assert "את כל המסגרות" in prompt


def test_loop_puts_units_from_database_in_system_prompt(fake_tools, monkeypatch):
    monkeypatch.setattr("tools.db_tools.list_units", lambda: {"units": [{"unit_id": "U9", "name": "מחלקת ניסוי"}]})
    fake = FakeLLM([says("ok")])
    loop.run_agent("דוח", fake)
    assert "- U9: מחלקת ניסוי" in fake.seen[0][0]["content"]


def test_loop_still_runs_when_database_is_missing(fake_tools, monkeypatch):
    monkeypatch.setattr("tools.db_tools.list_units", lambda: {"error": "בסיס הנתונים לא נמצא"})
    res = loop.run_agent("דוח", FakeLLM([says("ok")]))
    assert res["answer"] == "ok"


# ---------------------------------------------------------------- Gemini 3: thought_signature
SIGNATURE = {"extra_content": {"google": {"thought_signature": "abc123"}}}


def test_parse_keeps_provider_extra_fields_of_tool_call():
    tc = Obj(id="x1", function=Obj(name="get_unit", arguments="{}"), model_extra=SIGNATURE)
    resp = Obj(choices=[Obj(message=Obj(content=None, tool_calls=[tc]))])
    assert llm.parse(resp).tool_calls[0].extra == SIGNATURE


def test_loop_sends_thought_signature_back_with_the_tool_call(fake_tools):
    signed = ToolCall("c1", "get_unit", json.dumps({"unit_id": "U1", "report_date": "2026-11-05"}), extra=SIGNATURE)
    fake = FakeLLM([asks(signed), says("ok")])
    loop.run_agent("דוח", fake)
    echoed = fake.seen[1][-2]["tool_calls"][0]
    assert echoed["extra_content"] == {"google": {"thought_signature": "abc123"}}


def test_unexpected_model_error_becomes_message_not_traceback(fake_tools):
    res = loop.run_agent("x", FakeLLM([StatusError(400)]))
    assert res["answer"] is None
    assert "400" in res["error"]
    assert res["unavailable"] is False


def test_today_is_in_system_prompt(fake_tools, monkeypatch):
    monkeypatch.setattr("tools.db_tools.list_units", lambda: {"units": []})
    fake = FakeLLM([says("ok")])
    loop.run_agent("תעבדי את ההודעות של היום", fake, today="2026-11-12")
    assert "היום הוא 2026-11-12" in fake.seen[0][0]["content"]


def test_no_today_means_no_date_section():
    from agent.prompts import build_system_prompt
    assert "היום הוא" not in build_system_prompt(None)
