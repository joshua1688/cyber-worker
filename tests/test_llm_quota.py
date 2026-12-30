"""云端模型额度不够：说清是哪一种、怎么办；谷歌的工具调用格式。"""
import json

from cyber_worker.engine.ports.llm import Message
from cyber_worker.infra.llm import providers
from cyber_worker.infra.llm.build import make
from cyber_worker.infra.llm.client import _wire
from cyber_worker.infra.llm.quota import explain

LITE = "gemini-3.5-flash-lite"


def body(violations, delay=None):
    details = [{"@type": "QuotaFailure", "violations": violations}]
    if delay:
        details.append({"@type": "RetryInfo", "retryDelay": delay})
    return json.dumps([{"error": {"code": 429, "message": "You exceeded your current quota, please check your billing.",
                                  "details": details}}])


MINUTE = "GenerateContentInputTokensPerModelPerMinute-FreeTier"
DAY = "GenerateRequestsPerDayPerProjectPerModel-FreeTier"


def test_model_too_small_for_one_step():
    e = explain(body([{"quotaId": MINUTE, "quotaValue": "16000"}], "30s"), "models/gemma-4-26b-a4b-it",
                42000, suggest=LITE)
    assert "1.6 万" in str(e) and "4.2 万" in str(e) and LITE in e.hint and e.wait is None


def test_minute_quota_waits():
    e = explain(body([{"quotaId": MINUTE, "quotaValue": "250000"}], "18.5s"), LITE, 42000, suggest=LITE)
    assert e.wait == 19.5


def test_no_free_quota_and_day_quota():
    paid = explain(body([{"quotaId": DAY}, {"quotaId": MINUTE}], "9s"), "gemini-pro-latest", 100)
    assert "付费" in str(paid) and paid.wait is None
    day = explain(body([{"quotaId": DAY, "quotaValue": "20"}], "9s"), "m", 100)
    assert "今天" in str(day) and day.wait is None


def test_other_services():
    assert "余额" in str(explain('{"error": {"message": "Insufficient Balance"}}', "m", 100, status=402))
    assert explain("busy", "m", 100, retry_after="3").wait == 4
    assert explain("busy", "m", 100, retry_after="3600").wait is None


def test_google_tool_call_carries_a_signature():
    m = Message("assistant", "", tool_call=("open", {"target": "计算器"}), call_id="c1")
    assert "extra_content" in _wire(m, True)["tool_calls"][0]
    assert "extra_content" not in _wire(m)["tool_calls"][0]


def test_unknown_field_does_not_turn_tools_off(monkeypatch):
    """服务不认「别想」这个字段时去掉再问，不当成不支持工具。"""
    from cyber_worker.engine.ports.llm import LLMError
    llm = make("openai", "https://api.example.com/v1", "m", key="k")
    seen = []

    def stream(b, calls=None, limit=None):
        seen.append(b)
        if "chat_template_kwargs" in b:
            raise LLMError("Unknown name", 400)
        calls[0] = {"name": "open", "arguments": "{}"}
        return ""

    monkeypatch.setattr(llm, "_stream", stream)
    assert llm.chat_tool([Message("user", "x")], [{}]) == ("open", {})
    assert llm.tools_ok and len(seen) == 2


def test_google_never_gets_local_fields():
    llm = make("gemini", providers.get("gemini").base_url, LITE, key="k", effort="medium")
    assert llm.google and llm.suggest == LITE and "chat_template_kwargs" not in llm._no_think()


def test_model_list_hides_what_cannot_chat():
    got = providers.usable(providers.get("gemini"), [
        "models/gemini-2.5-pro-preview-tts", "models/gemini-3-pro-image", "models/gemma-4-31b-it", f"models/{LITE}"])
    assert got == [f"models/{LITE}", "models/gemma-4-31b-it"]
