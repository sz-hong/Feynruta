"""W5q：重連回島後重新宣告 pos_batch_v1（specs/protocol.md「啟用與版本協商」W5q 條）。

斷線重連、Server 把人放回原島（新登入後的第一則 EXP_WORLD）時，Client 在這次 AUTH 帶 pos_batch_v1 才對原島
再送一次 JOIN_ROOM（不帶 fresh），每次登入最多一次；JOIN_ROOM 失敗不提示。Server 重送的那一輪快照
（EXP_WORLD → EXP_LAB → EXP_STATE → 進行中的關主 EXP_BATTLE）Client 丟掉：畫面與快取都不動。
Server 訊息一律用 shared.protocol 建立；送出的 payload 經 FakeWs 以 client_message 驗證。
"""
from __future__ import annotations

import pytest

from client.tests.test_lab_app import WORLD, FakeWs, lab  # noqa: F401
from client.tests.test_w5g_app import BATTLE, BOSS, ENC, OFFER, battle_msg
from shared.protocol import error, ErrorCode, result, server_message

pytest.importorskip("PySide6")

CODE = "ISLE1"
FEATS = ["exp_ai_v1", "pos_batch_v1"]


@pytest.fixture
def w(qtbot):
    from client.app import MainWindow

    win = MainWindow(load_page=False)
    qtbot.addWidget(win)
    win.ws = FakeWs()
    win.state.user = "alice"
    return win


def auth(w, feats=FEATS):
    w._on_message(result(0, {"user": "alice", **({"features": feats} if feats is not None else {})}))


def joins(w):
    return [(p, cb) for t, p, cb in w.ws.sent if t == "JOIN_ROOM"]


def page(w, t=None):
    return [e for e in w.bridge.sent if e["kind"] == "exp" and (t is None or e["type"] == t)]


def toasts(w):
    return [e for e in w.bridge.sent if e["kind"] == "toast"]


def landed(w, feats=FEATS):
    """第一次登入、建島、收到快照：在島上。"""
    auth(w, feats)
    w.start_expedition({"pack_id": "p", "team_size": 2})
    t, p, cb = w.ws.sent[-1]
    assert t == "CREATE_ROOM"
    cb(result(len(w.ws.sent), {"code": CODE, "exp_ai": 1}))
    w._on_message(server_message("EXP_WORLD", WORLD))
    w._on_message(server_message("EXP_STATE", {"hp": 10, "private": None}))
    assert w.screen == "explore"
    w.ws.sent.clear()


def reconnect(w, feats=FEATS, restore=True, lab_payload=None):
    """斷線 → 重連（ws：先 connected、再 AUTH 的 RESULT）→ Server 補第一輪快照（on_authenticated）。"""
    w._on_status("reconnecting")
    w._on_status("connected")
    auth(w, feats)
    if restore:
        w._on_message(server_message("EXP_WORLD", WORLD))
        if lab_payload is not None:
            w._on_message(server_message("EXP_LAB", {"lab": lab_payload}))
        w._on_message(server_message("EXP_STATE", {"hp": 9, "private": None}))


def snapshot(w, lab_payload=None, battle=None):
    """Server 對已在房內的 JOIN_ROOM 重送的那一輪（resync）。"""
    w._on_message(server_message("EXP_WORLD", {**WORLD, "me": {"user": "alice", "x": 0, "z": 28, "heading": 0}}))
    if lab_payload is not None:
        w._on_message(server_message("EXP_LAB", {"lab": lab_payload}))
    w._on_message(server_message("EXP_STATE", {"hp": 9, "private": None}))
    if battle is not None:
        w._on_message(battle)


# ---------------------------------------------------------------- 什麼時候送
def test_w5q_reconnect_back_on_the_island_redeclares_once_without_fresh(w):
    landed(w)
    reconnect(w)
    js = joins(w)
    assert len(js) == 1
    p, _ = js[0]
    assert p == {"code": CODE, "team": "A", "exp_ai_v1": True, "pos_batch_v1": True}   # 不帶 fresh
    w._on_message(server_message("EXP_WORLD", WORLD))               # 之後的 EXP_WORLD（不是登入後第一則）不再送
    assert len(joins(w)) == 1


def test_w5q_once_per_login_and_again_after_the_next_drop(w):
    landed(w)
    reconnect(w)
    joins(w)[0][1](result(1, {"room": {"code": CODE, "teams": {"A": ["alice"], "B": []}, "capacity": 2, "mode": "expedition"}}))
    snapshot(w)
    reconnect(w)
    assert len(joins(w)) == 2


@pytest.mark.parametrize("feats", [None, ["exp_ai_v1"], []])
def test_w5q_older_server_or_switch_off_never_redeclares(w, feats):
    landed(w, feats=FEATS)
    reconnect(w, feats=feats)
    assert joins(w) == []


def test_w5q_not_restored_to_the_island_never_joins(w):
    landed(w)
    reconnect(w, restore=False)                                     # 寬限過了、島關了：Server 沒有補快照
    assert joins(w) == []
    w.set_screen("lobby")                                           # 被移到大廳
    w.start_expedition({"pack_id": "p", "team_size": 1})            # 自己再建一座島：照舊在 CREATE_ROOM 宣告
    t, p, cb = w.ws.sent[-1]
    cb(result(len(w.ws.sent), {"code": "NEW1", "exp_ai": 1}))
    w._on_message(server_message("EXP_WORLD", WORLD))
    assert joins(w) == [] and p["pos_batch_v1"] is True


def test_w5q_first_login_is_not_a_reconnect(w):
    auth(w)
    w._on_message(server_message("EXP_WORLD", WORLD))              # 程式剛開就被放回島上：不知道代號，不送
    assert joins(w) == []


def test_w5q_failed_rejoin_stays_on_the_island_quietly(w):
    landed(w)
    reconnect(w)
    before = len(w.bridge.sent)
    joins(w)[0][1](error(1, ErrorCode.ROOM_NOT_FOUND, "gone"))
    assert w.screen == "explore" and toasts(w) == [] and w.bridge.sent[before:] == []
    w._on_message(server_message("EXP_STATE", {"hp": 8, "private": None}))   # 之後的推送照常
    assert page(w, "EXP_STATE")[-1]["payload"]["hp"] == 8


# ---------------------------------------------------------------- 丟掉重送的快照
def accepted(w):
    joins(w)[0][1](result(1, {"room": {"code": CODE, "teams": {"A": ["alice"], "B": []}, "capacity": 2, "mode": "expedition"}}))


def test_w5q_resync_snapshot_never_reaches_the_page_or_the_caches(w):
    landed(w)
    L = lab()
    reconnect(w, lab_payload=L)
    w.exp["EXP_SCENE"] = {"labs": []}                              # 探測、學徒的快取也不能被重送的 EXP_WORLD 清掉
    w.exp["EXP_GUIDE"] = {"hint": "x"}
    exp_before = {k: v for k, v in w.exp.items()}
    n = len(w.bridge.sent)
    accepted(w)
    w._on_message(server_message("EXP_PLAYERS_BATCH", {"players": [{"user": "bob", "x": 1, "z": 2, "heading": 0, "age_ms": 0}]}))
    snapshot(w, lab_payload=lab(phase="operate"))
    kinds = [(e["kind"], e.get("type")) for e in w.bridge.sent[n:]]
    assert kinds == [("exp", "EXP_PLAYERS_BATCH")], kinds          # 中間夾著的照常；快照都沒到網頁
    assert w.exp == exp_before and toasts(w) == []
    w._on_message(server_message("EXP_LAB", {"lab": lab(phase="operate")}))   # 之後真的更新照常
    w._on_message(server_message("EXP_STATE", {"hp": 7, "private": None}))
    assert [e["type"] for e in page(w)][-2:] == ["EXP_LAB", "EXP_STATE"]


def test_w5q_avatar_does_not_jump_back_after_moving(w):
    landed(w)
    reconnect(w)
    w.exp_move(5.0, 40.0, 0.0)                                     # 重連後已經走了
    accepted(w)
    n = len(w.bridge.sent)
    snapshot(w)                                                     # 快照裡的 me 是舊位置
    assert w.bridge.sent[n:] == []                                  # 化身不被拉回舊位置（網頁沒收到那則 EXP_WORLD）


def test_w5q_open_boss_battle_snapshot_is_dropped_and_live_rounds_pass(w):
    landed(w)
    reconnect(w)
    w._on_message(battle_msg(mode_offer=OFFER))                     # 第一輪快照裡的關主回合
    boss = dict(w.boss)
    accepted(w)
    n = len(w.bridge.sent)
    snapshot(w, battle=battle_msg(mode_offer=OFFER))
    assert w.bridge.sent[n:] == [] and w.boss == boss
    w._on_message(battle_msg(next_question={"type": "talk", "prompt": "說說看", "concept_id": "c1"}))   # 下一回合照常
    assert page(w, "EXP_BATTLE")[-1]["payload"]["encounter_id"] == BOSS


def test_w5q_live_battle_after_a_snapshot_without_a_boss_round_passes(w):
    landed(w)
    reconnect(w)
    accepted(w)
    snapshot(w)
    n = len(w.bridge.sent)
    w._on_message(server_message("EXP_BATTLE", {"encounter_id": BOSS, "encounter": ENC, "battle": BATTLE}))
    assert [e["type"] for e in w.bridge.sent[n:] if e["kind"] == "exp"] == ["EXP_BATTLE"]


def test_w5q_switch_off_battle_round_update_right_after_the_snapshot_passes(w):
    """關主方式開關關著：Server 不重送 EXP_BATTLE；緊接著來的回合結算（不帶 encounter）不能被當成副本丟掉。"""
    landed(w)
    reconnect(w)
    w._on_message(server_message("EXP_BATTLE", {"encounter_id": BOSS, "encounter": ENC, "battle": BATTLE}))
    accepted(w)
    snapshot(w)
    n = len(w.bridge.sent)
    w._on_message(server_message("EXP_BATTLE", {"encounter_id": BOSS, "battle": {**BATTLE, "hp": 4, "round": 2}}))
    assert [e["payload"]["battle"]["hp"] for e in w.bridge.sent[n:] if e.get("type") == "EXP_BATTLE"] == [4]


def test_w5q_battle_won_before_the_snapshot_drops_nothing_after_it(w):
    landed(w)
    reconnect(w)
    w._on_message(battle_msg(mode_offer=OFFER))
    w._on_message(server_message("EXP_BATTLE", {"encounter_id": BOSS, "battle": {**BATTLE, "hp": 0, "won": True}}))
    accepted(w)
    snapshot(w)                                                     # 已經打完：Server 不重送 EXP_BATTLE
    n = len(w.bridge.sent)
    w._on_message(server_message("EXP_BATTLE", {"encounter_id": "z1-boss", "encounter": {**ENC, "encounter_id": "z1-boss"},
                                                "battle": BATTLE, "start": True}))
    assert [e["type"] for e in w.bridge.sent[n:] if e["kind"] == "exp"] == ["EXP_BATTLE"]


def test_w5q_older_server_extra_joined_frame_is_harmless(w):
    landed(w)
    reconnect(w)
    accepted(w)
    snapshot(w)
    n = len(w.bridge.sent)
    w._on_message(server_message("EXP_PLAYERS", {"user": "alice", "x": 0, "z": 28, "heading": 0, "joined": True}))
    assert [e["type"] for e in w.bridge.sent[n:]] == ["EXP_PLAYERS"]   # 網頁略過自己那一筆（explore.js upsertOther）


@pytest.mark.parametrize("order", ["resend_first", "rejoin_first"])
def test_w5q_pending_lab_actions_are_resent_and_their_replies_still_apply(w, order):
    landed(w)
    w._on_message(server_message("EXP_LAB", {"lab": lab()}))
    w.send("EXP_LAB", {"lab_id": "L1", "action_id": "m1", "action": "move", "control_id": "sun", "value_id": "a45", "rev": 0})
    w.ws.sent.clear()
    reconnect(w, lab_payload=lab())
    types = [t for t, _, _ in w.ws.sent]
    assert types == ["EXP_LAB", "JOIN_ROOM"], types                 # 重送在前（connected 時），重新宣告在後
    lab_cb = w.ws.sent[0][2]
    reply = result(1, {"lab": lab(phase="operate", controls={"sun": {"holder": "alice", "value_id": "a45", "rev": 1,
                                                                      "idle_ms": None, "noon_any": False}})})
    if order == "resend_first":
        lab_cb(reply)
        accepted(w)
        snapshot(w, lab_payload=lab())
    else:
        accepted(w)
        snapshot(w, lab_payload=lab())
        lab_cb(reply)
    assert w.exp["EXP_LAB"]["lab"]["controls"]["sun"]["value_id"] == "a45"   # 舊快照沒有把拉桿拉回去
    assert toasts(w) == []


def test_w5q_leaving_the_island_before_the_snapshot_disarms(w):
    landed(w)
    reconnect(w)
    accepted(w)
    w.set_screen("lobby")                                           # 例如島關了、被移到大廳
    n = len(page(w, "EXP_WORLD"))
    w._on_message(server_message("EXP_WORLD", WORLD))              # 之後真的登上一座島：照常處理
    assert len(page(w, "EXP_WORLD")) == n + 1 and w.screen == "explore"
