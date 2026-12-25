"""W5m A：移動的位置每房每 0.1 秒合併成一則 EXP_PLAYERS_BATCH（SPEC-PROTO 啟用與版本協商、expedition EXP_MOVE／
EXP_PLAYERS_BATCH）。只送宣告 pos_batch_v1 的人；沒宣告的人照舊收逐則的 EXP_PLAYERS；沒人宣告時與 W5k 完全相同。
收件人過濾和 EXP_PLAYERS 相同（§2.5 閘門），內容相同的收件人共用一則、內容不同的各自一則。"""
from __future__ import annotations

from backend.game.expedition.game import MOVE_INTERVAL, POS_TICK
from backend.game.plan import LabPlan
from backend.tests.test_lab_kit import Box
from shared.protocol import (EmptyPayload, ExpChatPayload, ExpInteractPayload, ExpMovePayload, ExpPlayersBatchMsg,
                             ProtocolError)

import pytest


def _box(users=("amy", "ben", "cal"), batch=("ben", "cal")):
    b = Box(users)
    for u in batch:
        b.g.set_pos_batch(u, True)
    for u in users:                                          # 分開站，免得互問或遭遇的檢查干擾
        p = b.p(u)
        p.x, p.z = b.enc.x + 20 + 3 * users.index(u), b.enc.z + 20
    b.clock.advance(1)
    b.clear_sent()
    return b


def _move(b, user, dx=0.5):
    p = b.p(user)
    _, outs = b.g.handle(user, "EXP_MOVE", ExpMovePayload(x=p.x + dx, z=p.z, heading=0.25))
    b.deliver(outs)
    return outs


def _timer(b):
    outs = []
    for it in b.g.on_timer(b.clock.t):
        if isinstance(it, LabPlan):
            b.run(it)
        else:
            outs.append(it)
    b.deliver(outs)
    return outs


def _walk(b, user, seconds, step=0.1):
    """真實 Client：每 0.1 秒送一次移動；中間讓計時器照到期時間跑。"""
    t_end = b.clock.t + seconds
    while b.clock.t < t_end - 1e-9:
        _move(b, user)
        nxt = b.clock.t + step
        while True:
            nd = b.g.next_deadline()
            if nd is None or nd > nxt:
                break
            b.clock.t = max(b.clock.t, nd)
            _timer(b)
        b.clock.t = nxt


def _batches(b, user):
    return [m["payload"]["players"] for m in b.got(user, "EXP_PLAYERS_BATCH")]


def _moves(b, user, mover):
    return [m["payload"] for m in b.got(user, "EXP_PLAYERS") if m["payload"]["user"] == mover]


def _pos(b, u):
    p = b.p(u)
    return (round(p.x, 2), round(p.z, 2))


# ---------------------------------------------------------------- 合併、收件人、時機

def test_ac_w5m_a1_batch_users_get_one_frame_per_tick_and_no_per_move_frames():
    b = _box()
    _walk(b, "amy", 1.0)
    for v in ("ben", "cal"):
        frames = _batches(b, v)
        assert 8 <= len(frames) <= 11, len(frames)             # 每 0.1 秒最多一則
        assert all(len(f) == 1 and f[0]["user"] == "amy" for f in frames)
        assert (frames[-1][0]["x"], frames[-1][0]["z"]) == _pos(b, "amy")
        assert _moves(b, v, "amy") == []                       # 不再收逐則的移動
    assert _batches(b, "amy") == []                            # 本人只會有自己那一筆：不送


def test_ac_w5m_a1_identical_contents_are_one_outbound_encoded_once():
    b = _box()
    _move(b, "amy")
    b.clock.advance(POS_TICK)
    outs = [ob for ob in _timer(b) if ob.message["type"] == "EXP_PLAYERS_BATCH"]
    assert len(outs) == 1 and sorted(b.g.recipients(outs[0])) == ["ben", "cal"]
    ExpPlayersBatchMsg.model_validate(outs[0].message["payload"])
    entry = outs[0].message["payload"]["players"][0]
    assert entry["user"] == "amy" and entry["age_ms"] == round(POS_TICK * 1000)


def test_ac_w5m_a1_newest_position_per_player_and_every_mover_in_one_frame():
    b = _box()
    _move(b, "amy")
    b.clock.advance(0.03)
    _move(b, "amy")
    _move(b, "ben")
    b.clock.advance(0.03)
    _move(b, "amy")
    b.clock.advance(POS_TICK)
    _timer(b)
    frames = _batches(b, "cal")
    assert len(frames) == 1
    got = {e["user"]: (e["x"], e["z"]) for e in frames[0]}
    assert got == {"amy": _pos(b, "amy"), "ben": _pos(b, "ben")}
    ages = {e["user"]: e["age_ms"] for e in frames[0]}
    assert ages == {"amy": 100, "ben": 130}
    assert [len(f) for f in _batches(b, "ben")] == [2]         # ben 也收到（含自己那一筆，Client 略過）


def test_ac_w5m_a2_no_timer_while_nobody_moves():
    b = _box()
    assert b.g.move_deadline() is None and b.g.batch_due is None      # 擴充房的其他截止時間（實驗、集合）另計
    _move(b, "amy")
    assert b.g.move_deadline() == pytest.approx(b.clock.t + POS_TICK)
    b.clock.advance(POS_TICK)
    _timer(b)
    assert b.g.move_deadline() is None and not b.g.pos_dirty
    b.clock.advance(5)
    assert _timer(b) == []


def test_ac_w5m_a2_all_others_batch_means_no_per_move_timer_either():
    """其他人都宣告了：逐則的節流計時器也不排（沒有收件人）。"""
    b = _box(("amy", "ben"), batch=("ben",))
    _move(b, "amy")
    b.clock.advance(0.01)
    _move(b, "amy")
    assert b.g.move_due == {} and b.g.move_deadline() == pytest.approx(b.clock.t - 0.01 + POS_TICK)


def test_ac_w5m_a3_pending_position_goes_out_before_the_movers_next_successful_action():
    b = _box()
    _move(b, "amy")
    b.clock.advance(0.02)
    _move(b, "amy")
    b.clear_sent()
    reply, outs = b.g.handle("amy", "EXP_CHAT", ExpChatPayload(text="hi"))
    b.deliver(outs)
    types = [m["type"] for u, m in b.sent if u == "ben"]
    assert types[:2] == ["EXP_PLAYERS_BATCH", "EXP_CHAT"], types
    assert [(e["x"], e["z"]) for e in _batches(b, "ben")[0]] == [_pos(b, "amy")]
    assert "amy" not in b.g.pos_dirty and b.g.batch_due is None


def test_ac_w5m_a3_a_failed_action_leaves_the_pending_position_for_the_timer():
    b = _box()
    _move(b, "amy")
    b.clear_sent()
    with pytest.raises(ProtocolError):
        b.g.handle("amy", "EXP_INTERACT", ExpInteractPayload(encounter_id="no-such-encounter"))
    assert "amy" in b.g.pos_dirty and _batches(b, "ben") == []
    b.clock.advance(POS_TICK)
    _timer(b)
    assert [(e["x"], e["z"]) for e in _batches(b, "ben")[0]] == [_pos(b, "amy")]


def test_ac_w5m_a3_only_the_actor_is_flushed_early_others_wait_for_the_tick():
    b = _box()
    _move(b, "amy")
    _move(b, "ben")
    b.clear_sent()
    reply, outs = b.g.handle("amy", "EXP_CHAT", ExpChatPayload(text="hi"))
    b.deliver(outs)
    assert [[e["user"] for e in f] for f in _batches(b, "cal")] == [["amy"]]
    assert list(b.g.pos_dirty) == ["ben"] and b.g.batch_due is not None


# ---------------------------------------------------------------- 相容

def test_ac_w5m_a4_a_legacy_viewer_keeps_per_move_frames_exactly_as_before():
    b = _box(batch=("ben",))
    _move(b, "amy")
    b.clock.advance(MOVE_INTERVAL / 5)
    _move(b, "amy")                                            # 節流：待送
    b.clock.advance(MOVE_INTERVAL)
    _timer(b)
    assert [(m["x"], m["z"]) for m in _moves(b, "cal", "amy")][-1] == _pos(b, "amy")
    assert len(_moves(b, "cal", "amy")) == 2
    assert _batches(b, "cal") == []
    assert _moves(b, "ben", "amy") == []


def test_ac_w5m_a5_nobody_declared_is_the_w5k_behaviour():
    b = _box(batch=())
    _walk(b, "amy", 0.5)
    assert b.g.batch_due is None and not b.g.pos_dirty
    assert all(m["type"] != "EXP_PLAYERS_BATCH" for _, m in b.sent)
    assert len(_moves(b, "ben", "amy")) == 5


def test_ac_w5m_a5_declaration_follows_the_latest_call_and_leaving_clears_it():
    b = _box()
    b.g.set_pos_batch("ben", False)                            # 重連到沒宣告的 Client
    _move(b, "amy")
    b.clock.advance(POS_TICK)
    _timer(b)
    assert _batches(b, "ben") == [] and len(_moves(b, "ben", "amy")) == 1
    assert len(_batches(b, "cal")) == 1
    b.deliver(b.g.remove_player("cal"))
    assert "cal" not in b.g.pos_batch
    b.clear_sent()
    _move(b, "amy")
    assert b.g.batch_due is None and not b.g.pos_dirty          # 沒有人宣告了：回到逐則


def test_ac_w5m_a5_a_batch_without_its_recipient_list_is_never_delivered():
    from backend.game.base import ALL, Outbound
    from shared.protocol import server_message
    b = _box()
    ob = Outbound(ALL, server_message("EXP_PLAYERS_BATCH", {"players": [
        {"user": "amy", "x": 1.0, "z": 2.0, "heading": 0.0, "age_ms": 0}]}))
    assert b.g.recipients(ob) == set()


def test_ac_w5m_a7_schema_is_strict():
    from shared.protocol import server_message
    ok = {"user": "amy", "x": 1.0, "z": 2.0, "heading": 0.0, "age_ms": 5}
    server_message("EXP_PLAYERS_BATCH", {"players": [ok]})
    for bad in ({"players": []}, {"players": [ok, ok]}, {"players": [{**ok, "joined": True}]},
                {"players": [{**ok, "age_ms": 1001}]}, {"players": [ok], "extra": 1},
                {"players": [{k: v for k, v in ok.items() if k != "age_ms"}]}):
        with pytest.raises(ValueError):
            server_message("EXP_PLAYERS_BATCH", bad)


# ---------------------------------------------------------------- 隱私（§2.5 閘門）

def _frozen_amy():
    b = Box(("amy", "ben", "eve"))
    for u in ("ben", "eve"):
        b.g.set_pos_batch(u, True)
    eve = b.p("eve")
    eve.x, eve.z = b.enc.x + 30, b.enc.z + 30
    b.interact("amy", "group_lab")
    lab = b.lab_id("amy")
    b.lab("ben", "join", lab_id=lab)
    b.lab("amy", "start")
    b.clock.advance(2)
    b.lab("amy", "predict", choice_id="inside", level=2)
    b.leave("amy")
    assert "amy" in b.g.labs[lab].frozen_pos and b.g._gate_active(b.g.labs[lab])
    b.clock.advance(1)
    b.clear_sent()
    return b, lab


def test_ac_w5m_a6_a_frozen_mover_is_left_out_of_the_groups_frame_and_contents_are_split():
    b, lab = _frozen_amy()
    _move(b, "amy", 2)
    _move(b, "eve", 1)
    b.clock.advance(POS_TICK)
    outs = [ob for ob in _timer(b) if ob.message["type"] == "EXP_PLAYERS_BATCH"]
    assert b.g._gate_active(b.g.labs[lab])
    by = {frozenset(b.g.recipients(ob)): [e["user"] for e in ob.message["payload"]["players"]] for ob in outs}
    assert by == {frozenset({"ben"}): ["eve"], frozenset({"eve"}): ["amy", "eve"]}
    assert all("amy" not in [e["user"] for e in f] for f in _batches(b, "ben"))
    assert [e["user"] for e in _batches(b, "eve")[0]] == ["amy", "eve"]


def test_ac_w5m_a6_frozen_mover_alone_sends_nothing_to_the_group_and_the_gate_close_sends_the_newest():
    b, lab = _frozen_amy()
    _move(b, "amy", 2)
    b.clock.advance(POS_TICK)
    _timer(b)
    assert _batches(b, "ben") == [] and _moves(b, "ben", "amy") == []
    reply, outs = b.g.handle("amy", "EXP_LOG", EmptyPayload())     # 本人動作前的補送也一樣
    b.deliver(outs)
    assert _batches(b, "ben") == []
    b.clear_sent()
    b.lab("ben", "predict", choice_id="inside", level=1)           # 閘門關：補送目前位置（逐則，給所有人）
    assert [(m["x"], m["z"]) for m in _moves(b, "ben", "amy")][-1] == _pos(b, "amy")
