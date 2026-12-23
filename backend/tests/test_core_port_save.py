"""G01 W5（G10）：存檔欄位 eai_v1.port（SYNC §3.1「port」列）的讀取預設值、寫回與選擇的套用。"""
from __future__ import annotations

import copy

import pytest

from backend.game.expedition import port as lab_port
from backend.store.db import PORT_DEFAULT, port_state, with_port

CARD = {"card_id": "card_1", "kind": "supported_retry", "template_id": "port_retry_1", "text": "再試一次。",
        "target": {"concept_id": "seasons", "point_id": "p1"}, "reason_key": "corrected_once",
        "state": "offered", "created_at": 12.5, "basis": ["ev_1"]}


@pytest.mark.parametrize("save", [None, {}, {"lights": 3}, {"eai_v1": {"v": 1}}, {"eai_v1": "bad"},
                                  {"eai_v1": {"port": "bad"}}, {"eai_v1": {"port": {}}}])
def test_old_or_broken_saves_read_as_defaults(save):
    assert port_state(save) == PORT_DEFAULT
    assert port_state(save) is not PORT_DEFAULT                      # 每次都是新的副本


def test_fields_are_normalized():
    raw = {"card": {**CARD, "state": "weird"}, "declined": [["a", "b", "c"], ["bad"], "x", ["a", "b", 3]] + [
        [f"k{i}", "c", "p"] for i in range(20)], "last_context": {"seasons/p1": "ctx1", "x": 3, "y": None},
        "recap_used": ["f1", 3, "f2"] + [f"r{i}" for i in range(70)]}
    st = port_state({"eai_v1": {"port": raw}})
    assert st["card"] is None                                         # state 不合法 → 沒有卡
    assert len(st["declined"]) == 16 and st["declined"][-1] == ["k19", "c", "p"]
    assert all(isinstance(d, list) and len(d) == 3 and all(isinstance(x, str) for x in d) for d in st["declined"])
    assert st["last_context"] == {"seasons/p1": "ctx1"}
    assert len(st["recap_used"]) == 64 and st["recap_used"][-1] == "r69" and all(isinstance(r, str) for r in st["recap_used"])
    assert port_state({"eai_v1": {"port": {"card": {**CARD, "card_id": "bad id"}}}})["card"] is None
    assert port_state({"eai_v1": {"port": {"card": CARD}}})["card"] == CARD


def test_with_port_leaves_other_fields_and_drops_the_default():
    save = {"lights": 3, "eai_v1": {"v": 1, "npc": {"p": {}}}, "x": 1}
    keep = copy.deepcopy(save)
    assert with_port(save, port_state(save)) == keep                  # 預設值不留鍵
    out = with_port(save, {**port_state(save), "card": CARD})
    assert out["eai_v1"]["port"]["card"] == CARD and out["eai_v1"]["npc"] == {"p": {}} and out["lights"] == 3
    assert save == keep                                               # 不改傳入的存檔
    assert with_port(None, {**PORT_DEFAULT, "card": CARD})["eai_v1"]["port"]["card"] == CARD


def test_lab_card_states_and_seen_variants_survive(monkeypatch):
    """W5-13：lab-engine 的卡會走到 landed／swapped／free；port.seen_variants ≤ 64。"""
    for st in ("offered", "chosen", "declined", "landed", "swapped", "free"):
        assert port_state({"eai_v1": {"port": {"card": {**CARD, "state": st}}}})["card"]["state"] == st
    seen = [f"v{i}" for i in range(70)] + [3]
    got = port_state({"eai_v1": {"port": {"seen_variants": seen}}})["seen_variants"]
    assert len(got) == 64 and got[-1] == "v69"
    assert PORT_DEFAULT["seen_variants"] == []


def test_defaults_match_lab_engine():
    eai: dict = {}
    assert lab_port.port_state(eai) == PORT_DEFAULT                  # 兩邊對舊存檔的預設值相同


def test_lab_choice_on_a_normalized_save():
    save = with_port({"lights": 1}, {**PORT_DEFAULT, "card": dict(CARD)})
    eai = copy.deepcopy(save["eai_v1"])
    assert lab_port.apply_choice(eai, "card_1", "decline") is True
    st = port_state({"eai_v1": eai})
    assert st["card"]["state"] == "declined" and st["declined"] == [["supported_retry", "seasons", "p1"]]
    assert lab_port.apply_choice(eai, "card_1", "accept") is False   # 已決定：不改（冪等）
