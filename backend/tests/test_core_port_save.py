"""G01 W5（G10）：存檔欄位 eai_v1.port（SYNC §3.1「port」列）的讀取預設值、寫回與選擇的套用。"""
from __future__ import annotations

import copy

import pytest

from backend.store.db import PORT_DEFAULT, apply_port_choice, port_state, with_port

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


def offered():
    return with_port({"lights": 1}, {**PORT_DEFAULT, "card": dict(CARD)})


def test_accept_is_idempotent():
    save, st, changed = apply_port_choice(offered(), "card_1", "accept")
    assert st == "chosen" and changed and port_state(save)["card"]["state"] == "chosen"
    again, st2, changed2 = apply_port_choice(save, "card_1", "accept")
    assert st2 == "chosen" and not changed2 and again == save
    assert port_state(save)["declined"] == []


def test_decline_records_the_target_once_and_is_idempotent():
    save, st, changed = apply_port_choice(offered(), "card_1", "decline")
    assert st == "declined" and changed
    p = port_state(save)
    assert p["card"]["state"] == "declined" and p["declined"] == [["supported_retry", "seasons", "p1"]]
    again, st2, changed2 = apply_port_choice(save, "card_1", "decline")
    assert st2 == "declined" and not changed2 and port_state(again)["declined"] == p["declined"]


def test_decline_fifo_and_no_duplicates():
    base = {**PORT_DEFAULT, "card": dict(CARD), "declined": [[f"k{i}", "c", "p"] for i in range(16)]}
    save, _, _ = apply_port_choice(with_port({}, base), "card_1", "decline")
    d = port_state(save)["declined"]
    assert len(d) == 16 and d[0] == ["k1", "c", "p"] and d[-1] == ["supported_retry", "seasons", "p1"]
    dup = {**PORT_DEFAULT, "card": dict(CARD), "declined": [["supported_retry", "seasons", "p1"]]}
    save, _, _ = apply_port_choice(with_port({}, dup), "card_1", "decline")
    assert port_state(save)["declined"] == [["supported_retry", "seasons", "p1"]]


def test_none_card_decline_records_nothing():
    none = {**CARD, "kind": "none", "target": None}
    save, st, _ = apply_port_choice(with_port({}, {**PORT_DEFAULT, "card": none}), "card_1", "decline")
    assert st == "declined" and port_state(save)["declined"] == []


@pytest.mark.parametrize("first,then", [("accept", "decline"), ("decline", "accept")])
def test_switching_after_a_choice_is_refused(first, then):
    save, _, _ = apply_port_choice(offered(), "card_1", first)
    with pytest.raises(ValueError):
        apply_port_choice(save, "card_1", then)


@pytest.mark.parametrize("save", [None, {}, with_port({}, {**PORT_DEFAULT, "card": {**CARD, "card_id": "card_2"}})])
def test_unknown_card_is_refused(save):
    with pytest.raises(LookupError):
        apply_port_choice(save, "card_1", "accept")
