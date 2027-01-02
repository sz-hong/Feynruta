"""ClaudeAI 的請求格式與錯誤分類（以假的 HTTP 傳輸層測試，不連網、不需金鑰）。"""
from __future__ import annotations

import json

import anthropic
import httpx2
import pytest

from backend.ai.claude import ClaudeAI
from backend.ai.client import FatalAIError, RetryableAIError

CARD = {"concept_id": "c", "points": [{"point_id": "p1", "name": "n", "content": "地軸傾斜", "source": "s"}],
        "acceptable": []}
FOG_IN = {"answer_card": CARD, "misconceptions": [{"id": "m1", "wrong": "離太陽近", "correct": "入射角", "why": "w"}]}


def _message(payload: dict, stop_reason: str = "end_turn") -> dict:
    return {"id": "msg_1", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
            "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
            "stop_reason": stop_reason, "stop_sequence": None,
            "usage": {"input_tokens": 10, "output_tokens": 10}}


def _client(handler) -> anthropic.AsyncAnthropic:
    return anthropic.AsyncAnthropic(api_key="test", max_retries=0,
                                    http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handler)))


async def test_request_shape_and_parsed_output():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        seen["headers"] = request.headers
        return httpx2.Response(200, json=_message({"items": [{
            "key": "k1", "verdict": "ok", "why_ok": True, "too_similar": False}]}))

    ai = ClaudeAI(_client(handler))
    out = await ai.call("verify_repair", {"answer_card": CARD, "items": [
        {"key": "k1", "concept_id": "c", "point_id": "p1", "chain": False, "text": "我的電話 0912345678，地軸傾斜",
         "why_wrong": None, "original": None, "point_content": "地軸傾斜"}]}, timeout=5)
    assert out["items"][0]["verdict"] == "ok"
    body = seen["body"]
    assert body["model"] == "claude-opus-5-5"
    assert body["output_config"]["effort"] == "medium"
    assert body["output_config"]["format"]["type"] == "json_schema"
    assert "thinking" not in body                      # 不關閉思考
    assert body["fallbacks"] == "default"
    assert "server-side-fallback-2026-07-01" in seen["headers"]["anthropic-beta"]
    assert body["system"][-1]["cache_control"] == {"type": "ephemeral"}   # 答案卡快取
    assert "0912345678" not in json.dumps(body, ensure_ascii=False)       # 個資已遮蔽
    assert body["messages"][-1]["role"] == "user"                         # 沒有 prefill


@pytest.mark.parametrize("status,exc", [(429, RetryableAIError), (500, RetryableAIError), (529, RetryableAIError),
                                        (400, FatalAIError), (401, FatalAIError)])
async def test_status_errors_are_classified(status, exc):
    ai = ClaudeAI(_client(lambda r: httpx2.Response(status, json={"type": "error", "error": {"type": "x", "message": "m"}})))
    with pytest.raises(exc):
        await ai.call("generate_fog", FOG_IN, 5)


async def test_refusal_is_fatal():
    ai = ClaudeAI(_client(lambda r: httpx2.Response(200, json=_message({"sentences": [], "reason_choices": [], "correct_choice": 0}, "refusal"))))
    with pytest.raises(FatalAIError):
        await ai.call("generate_fog", FOG_IN, 5)


async def test_connection_error_is_retryable():
    def handler(request):
        raise httpx2.ConnectError("down", request=request)

    with pytest.raises(RetryableAIError):
        await ClaudeAI(_client(handler)).call("generate_fog", FOG_IN, 5)


# ---------------------------------------------------------------- W5-16：exp_recap 走真的 ClaudeAI

RECAP_IN = {"facts": [{"fact_id": "f1", "kind": "success", "rule_text": "你自己完成了「一天中的變化」。",
                       "phrases": {"point": [{"phrase_id": "pt1", "text": "一天中的變化"}]}}],
            "templates": [{"template_id": "recap.success.1", "kind": "success", "text": "你自己完成了「{point}」。",
                           "slots": ["point"]}]}


async def test_exp_recap_schema_lets_the_model_fill_every_template_slot():
    """結構化輸出不支援任意鍵的物件（會變成只能是空物件）→ 每個句框槽位都要是明列的必填欄位。"""
    from backend.ai import recap
    from backend.ai.schemas import P1_SCHEMAS
    seen = {}

    def handler(request):
        seen.update(json.loads(request.content))
        return httpx2.Response(200, json=_message({"fact_id": "f1", "template_id": "recap.success.1",
                                                   "slots": {"point": "pt1"}}))

    ai = ClaudeAI(_client(handler), schemas=P1_SCHEMAS, effort={recap.KIND: recap.EFFORT})
    out = await ai.call(recap.KIND, RECAP_IN, 5)
    assert out == {"fact_id": "f1", "template_id": "recap.success.1", "slots": {"point": "pt1"}}
    schema = seen["output_config"]["format"]["schema"]
    slots = schema["properties"]["slots"]
    if "$ref" in slots:
        slots = schema["$defs"][slots["$ref"].rsplit("/", 1)[1]]
    want = {s for t in recap.TEMPLATES.values() for s in recap._slots(t["text"])}
    assert set(slots["properties"]) == set(slots["required"]) == want
    assert seen["output_config"]["effort"] == "low"


def test_exp_recap_is_registered_per_server_not_for_the_whole_process(monkeypatch):
    """旗標開才有 exp_recap；只影響那一台 Hub 的後端，不改 claude 模組的表（AC-AI-09）。"""
    from backend import main
    from backend.ai import claude
    from backend.config import Settings
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    before = (dict(claude.SCHEMAS), dict(claude.EFFORT))
    on = main._make_ai(Settings(ai="claude", exp_ai_enabled=True, port_cards=True)).backend
    off = main._make_ai(Settings(ai="claude")).backend
    assert (claude.SCHEMAS, claude.EFFORT) == before
    assert "exp_recap" in on.schemas and on.effort["exp_recap"] == "low" and "exp_recap" not in off.schemas
