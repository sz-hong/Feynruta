"""G01：LabPlan 型別、動作去重帳本與 JCS 雜湊（ADR-0001 §5.2、SPEC-EXP-SYNC §4.1、§4.2）。"""
from __future__ import annotations

import dataclasses
import hashlib

import pytest

from backend.game.plan import ActionLedger, LabPlan, jcs, payload_hash
from shared.protocol import ErrorCode, ProtocolError, parse_client_message


def lab_payload(**extra):
    return parse_client_message({"type": "EXP_LAB", "req_id": 3, "payload": {
        "lab_id": "lab_1", "action_id": "a2", "action": "predict", **extra}}).payload


# ---------------------------------------------------------------- JCS（RFC 8785）

def test_jcs_sorts_keys_and_drops_whitespace():
    assert jcs({"b": 2, "a": [1, True, None, "x"]}) == '{"a":[1,true,null,"x"],"b":2}'


def test_jcs_sorts_by_utf16_code_units():
    # RFC 8785 §3.2.3：以 UTF-16 code unit 排序（"\U0001F600" 的高代理 0xD83D 小於 "דּ" 0xFB33）
    assert jcs({"דּ": 1, "\U0001F600": 2}) == '{"\U0001F600":2,"דּ":1}'


def test_jcs_numbers_and_strings():
    assert jcs([1.0, 0.5, -0.0, 10**3]) == "[1,0.5,0,1000]"
    assert jcs("中\n\"\\\x01/") == '"中\\n\\"\\\\\\u0001/"'


def test_jcs_rejects_non_finite():
    with pytest.raises(ValueError):
        jcs(float("nan"))


def test_payload_hash_is_sha256_hex_of_jcs_without_req_id():
    p = {"lab_id": "lab_1", "action_id": "a1", "action": "join", "req_id": 9}
    expected = hashlib.sha256(jcs({"lab_id": "lab_1", "action_id": "a1", "action": "join"}).encode()).hexdigest()
    assert payload_hash(p) == expected and len(expected) == 64


def test_ac_sync_15_default_filled_payloads_hash_equal():
    """AC-SYNC-15：重送時多寫 use_charm: false、外層 req_id 不同 → 視為同內容。"""
    a = lab_payload(choice_id="c", level=1)
    b = lab_payload(choice_id="c", level=1, use_charm=False)
    assert payload_hash(a) == payload_hash(b)
    assert payload_hash(a) != payload_hash(lab_payload(choice_id="d", level=1))


# ---------------------------------------------------------------- 帳本（§4.2 規則表）

def test_ledger_new_then_duplicate_returns_original_result():
    led = ActionLedger(session_id=7)
    h = payload_hash({"x": 1})
    assert led.check("alice", "a1", h) is None
    led.record("alice", "a1", h, {"lab": {"phase": "predict"}})
    again = led.check("alice", "a1", h)
    assert again == {"lab": {"phase": "predict"}}
    again["lab"]["phase"] = "tampered"                        # 回傳的是副本
    assert led.check("alice", "a1", h) == {"lab": {"phase": "predict"}}


def test_ac_sync_11_same_action_id_different_hash_is_invalid_message():
    """AC-SYNC-11（帳本部分）：同 action_id 換內容 → INVALID_MESSAGE（action_id reused）。"""
    led = ActionLedger(session_id=7)
    led.record("alice", "a1", payload_hash({"c": "inside"}), {})
    with pytest.raises(ProtocolError) as e:
        led.check("alice", "a1", payload_hash({"c": "outside"}))
    assert e.value.code == ErrorCode.INVALID_MESSAGE and "reused" in e.value.message


def test_ledger_key_includes_username():
    led = ActionLedger(session_id=7)
    led.record("alice", "a1", "h1", {})
    assert led.check("bob", "a1", "h2") is None


def test_ac_sync_18_failed_attempt_is_not_recorded():
    """AC-SYNC-18（帳本部分）：前次錯誤沒有 record，同 action_id 換內容重送視為新動作。"""
    led = ActionLedger(session_id=7)
    assert led.check("alice", "a4", "h_old_rev") is None      # 得到 STALE_REVISION，未記錄
    assert led.check("alice", "a4", "h_new_rev") is None
    assert len(led) == 0


# ---------------------------------------------------------------- LabPlan（ADR-0001 §5.2）

def test_labplan_is_frozen_with_four_parts():
    calls = []
    plan = LabPlan(reply={"ok": 1}, writes=lambda tx: calls.append("w"), apply=lambda: calls.append("a"),
                   outbound=lambda: [])
    with pytest.raises(dataclasses.FrozenInstanceError):
        plan.reply = {}
    plan.writes(None)
    plan.apply()
    assert calls == ["w", "a"] and plan.outbound() == []


def test_labplan_noop():
    plan = LabPlan.noop()
    assert plan.reply == {} and plan.outbound() == [] and plan.is_noop
    plan.writes(None)
    plan.apply()


def test_payload_hash_is_over_the_default_filled_dump():
    """§4.1 第 3 點：雜湊對象是 model_dump(mode="json")「補齊預設值」後的 payload（未送的欄位以預設值 null 參與）。"""
    pl = parse_client_message({"type": "EXP_LAB", "payload": {
        "lab_id": "lab_1", "action_id": "a1", "action": "take", "control_id": "sun", "rev": 2}}).payload
    full = pl.model_dump(mode="json")
    assert full["choice_id"] is None and full["level"] is None
    full = {k: v for k, v in full.items() if not (k in ("text", "user") and v is None)}   # W4c：null 的新欄位不進雜湊
    assert payload_hash(pl) == hashlib.sha256(jcs(full).encode("utf-8")).hexdigest()
