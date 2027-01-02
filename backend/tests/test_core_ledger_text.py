"""G01 W5.16：動作帳本的每一筆是一個不可變的已編碼值（RESULT payload 的 JSON 文字），不是 deepcopy 的 dict。

QA（50 房、0.5 CPU）：每筆成功的 EXP_LAB 都把整個 RESULT（約 7 KB、很多小 dict）deepcopy 進帳本，整個場次都留著；
gen-2 GC 的暫停跟著追蹤的物件數變長（297–993 ms）。字串不被 GC 追蹤，也不必 deepcopy。
重送（duplicate）的位元組要和以前一樣：原 payload 加上 "duplicate": true，只有 req_id 不同。"""
from __future__ import annotations

import copy
import gc
import json

import pytest

from backend import main
from backend.game.plan import ActionLedger
from backend.tests.core_hub import FakeWS
from backend.tests.test_core_lab_path import lab, predict  # noqa: F401  （fixture）
from shared.protocol import result

PAYLOADS = [
    {"lab": {"phase": "predict", "members": [{"user": "小明", "status": "locked", "online": True}]},
     "private": {"stage": "locked", "draft": {"text": "太陽 \"直射\"\n下一行", "n": 1.5, "none": None}}},
    {},
    {"duplicate": False, "lab": {"phase": "x"}},          # 已有這個鍵：位置不變、值換成 true（與 {**p, "duplicate": True} 相同）
    {"a": (1, 2), "b": [{"c": {"d": []}}], "e": "\u2028"},
]


def old_reply(req_id, payload):
    """W5.16 以前：deepcopy 進帳本，重送時 conn.send(result(req_id, {**previous, "duplicate": True}))。"""
    return main.encode(result(req_id, {**copy.deepcopy(payload), "duplicate": True}))


@pytest.mark.parametrize("payload", PAYLOADS)
def test_replay_is_byte_identical_to_the_old_reply(payload):
    led = ActionLedger(session_id=7)
    led.record("alice", "a1", "h", payload)
    text = led.check_text("alice", "a1", "h")
    for req_id in (3, None, 2**40):
        assert ActionLedger.replay(req_id, text) == old_reply(req_id, payload)
    assert led.check("alice", "a1", "h") == json.loads(main.encode(payload))    # check() 仍回獨立的 dict


def test_an_entry_is_one_immutable_value_and_nothing_is_deep_copied(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("deepcopy")
    monkeypatch.setattr(copy, "deepcopy", boom)
    led = ActionLedger(session_id=7)
    reply = {"lab": {"members": [{"user": f"u{i}", "status": "locked"} for i in range(50)]}}
    led.record("alice", "a1", "h", reply)
    reply["lab"]["members"].clear()                       # 之後改原 dict：帳本不受影響
    digest, text = led._done[("alice", "a1")][:2]
    assert isinstance(text, str) and not gc.is_tracked(text)
    assert ActionLedger.replay(1, led.check_text("alice", "a1", "h")).count('"user"') == 50


def test_check_text_rules_match_check():
    led = ActionLedger(session_id=7)
    assert led.check_text("alice", "a1", "h") is None
    led.record("alice", "a1", "h", {"x": 1})
    with pytest.raises(Exception) as e:
        led.check_text("alice", "a1", "other")
    assert "reused" in str(e.value)
    assert led.check_text("bob", "a1", "h") is None


# ---------------------------------------------------------------- Hub：送出的位元組

@pytest.fixture
def raw(monkeypatch):
    """假連線另記下真正會送出的文字（starlette send_json 的格式＝main.encode）。"""
    sent: list = []
    real_json, real_text = FakeWS.send_json, FakeWS.send_text

    async def send_json(self, message):
        sent.append(main.encode(message))
        await real_json(self, message)

    async def send_text(self, text):
        sent.append(text)
        await real_text(self, text)
    monkeypatch.setattr(FakeWS, "send_json", send_json)
    monkeypatch.setattr(FakeWS, "send_text", send_text)
    return sent


def _results(raw, req_id):
    return [t for t in raw if t.startswith('{"type":"RESULT"') and json.loads(t)["req_id"] == req_id]


async def test_the_first_reply_and_the_resend_are_the_same_bytes_as_before(lab, raw):
    room = await lab.island()
    first = await lab.send("alice", "EXP_LAB", predict())
    again = await lab.send("alice", "EXP_LAB", predict())
    (t1,) = _results(raw, first["req_id"])
    (t2,) = _results(raw, again["req_id"])
    assert t1 == main.encode(result(first["req_id"], first["payload"]))
    assert t2 == old_reply(again["req_id"], first["payload"])
    assert room.game.handled == 1


async def test_a_resend_from_the_table_is_the_same_bytes(lab, raw):
    room = await lab.island()
    first = await lab.send("alice", "EXP_LAB", predict())
    room.game.action_ledger._done.clear()
    room.game.locked.clear()
    again = await lab.send("alice", "EXP_LAB", predict())
    (t2,) = _results(raw, again["req_id"])
    assert t2 == old_reply(again["req_id"], first["payload"])
    assert room.game.action_ledger.check_text("alice", "a1", room.game.action_ledger._done[("alice", "a1")][0])


async def test_a_resend_after_the_player_changed_state_replays_without_asking_the_game(lab, raw):
    """重送不經狀態機（例如之後已離組、場景已換）：照帳本原樣回，不重新過濾、不重演。"""
    room = await lab.island()
    first = await lab.send("alice", "EXP_LAB", predict())
    room.game.handle_raises = True                        # 狀態機此刻不接受任何動作
    again = await lab.send("alice", "EXP_LAB", predict())
    (t2,) = _results(raw, again["req_id"])
    assert t2 == old_reply(again["req_id"], first["payload"]) and room.game.handled == 1
