"""W5k：EXP_MOVE 一律保留最新位置；MOVE_INTERVAL（0.05 秒）只限廣播（coordinator 裁定；specs/expedition.md EXP_MOVE 列）。

- 位置立即套用，邊界與前線照樣夾住（快速連送也繞不過前線）。
- 間隔內的移動：廣播標記待送；間隔到（遊戲計時器）或本人下一個成功動作之前送出最新位置，每人每間隔最多一則；
  離開後、動作失敗、no-op 都不送，留給計時器；計時器送完就沒有截止時間（不會一直醒）。
- zone_entered 導演觸發點在節流的移動裡換區也只觸發一次。
- 正常節奏（每 0.1 秒一則）不會產生任何截止時間。
"""
from __future__ import annotations

import pytest

from backend.game.expedition.game import MOVE_INTERVAL
from backend.game.plan import LabPlan
from backend.tests.test_lab_kit import Box
from shared.protocol import ExpInteractPayload, ExpMovePayload, ProtocolError


def _box(exp_ai=1, users=("amy", "ben")):
    b = Box(users, seed=3)
    b.g.exp_ai = exp_ai
    b.sent.clear()
    return b


def _move(b, user, x, z):
    reply, out = b.g.handle(user, "EXP_MOVE", ExpMovePayload(x=x, z=z, heading=0.0))
    b.deliver(out)


def _pos_seen(b, viewer, mover):
    return [(m["payload"]["x"], m["payload"]["z"]) for u, m in b.sent
            if u == viewer and m["type"] == "EXP_PLAYERS" and m["payload"]["user"] == mover]


def _zone0(b):
    """遭遇旁邊（EXP_INTERACT 的距離內）。"""
    return (b.enc.x, b.enc.z + 1.0)


@pytest.mark.parametrize("exp_ai", [0, 1])
def test_w5k_throttled_move_is_applied_and_sent_once_when_the_interval_ends(exp_ai):
    b = _box(exp_ai)
    x0, z0 = _zone0(b)
    _move(b, "amy", x0, z0 + 0.5)
    b.clock.t += 0.02
    _move(b, "amy", x0 + 0.3, z0 + 0.6)
    b.clock.t += 0.01
    _move(b, "amy", x0 + 0.4, z0 + 0.7)                  # 同一間隔內又一則：只留最新
    p = b.g.players["amy"]
    assert (round(p.x, 2), round(p.z, 2)) == (round(x0 + 0.4, 2), round(z0 + 0.7, 2))
    assert len(_pos_seen(b, "ben", "amy")) == 1           # 第一則照常廣播，後兩則待送
    own = len(_pos_seen(b, "amy", "amy"))                 # （第一則是 ALL；Hub 送出時排除本人）
    due = b.g.move_deadline()
    assert due == pytest.approx(b.clock.t - 0.03 + MOVE_INTERVAL)
    assert b.g.next_deadline() <= due
    b.clock.t = due
    b.deliver([o for o in b.g.on_timer(due) if not isinstance(o, LabPlan)])
    seen = _pos_seen(b, "ben", "amy")
    assert len(seen) == 2 and seen[-1] == (round(x0 + 0.4, 2), round(z0 + 0.7, 2))
    assert len(_pos_seen(b, "amy", "amy")) == own         # 待送的那則只給別人
    assert b.g.move_deadline() is None                    # 送完就沒有截止時間


def test_w5k_normal_pace_never_sets_a_deadline():
    b = _box(0)
    x0, z0 = _zone0(b)
    for i in range(50):                                   # 10 則／秒
        b.clock.t += 0.1
        _move(b, "amy", x0, z0 + 0.01 * i)
        assert b.g.move_deadline() is None
    assert len(_pos_seen(b, "ben", "amy")) == 50


def test_w5k_next_action_flushes_first_and_failures_leave_it_to_the_timer():
    b = _box(1)
    x0, z0 = _zone0(b)
    _move(b, "amy", x0, z0 + 0.5)
    b.clock.t += 0.02
    _move(b, "amy", x0 + 0.2, z0 + 0.5)
    with pytest.raises(ProtocolError):                    # 失敗的動作：不送、仍待送
        b.g.handle("amy", "EXP_INTERACT", ExpInteractPayload(encounter_id="nope"))
    assert "amy" in b.g.move_due and len(_pos_seen(b, "ben", "amy")) == 1
    # 成功的動作（再一次 EXP_MOVE 以外）：先送待送的位置，再送動作本身的訊息
    res = b.g.handle("amy", "EXP_INTERACT", ExpInteractPayload(encounter_id=b.enc_id, path="solo_lab"))
    assert isinstance(res, LabPlan)
    assert "amy" in b.g.move_due                           # plan 還沒提交：還沒送
    b.run(res)
    assert "amy" not in b.g.move_due
    seen = _pos_seen(b, "ben", "amy")
    assert len(seen) == 2 and seen[-1] == (round(x0 + 0.2, 2), round(z0 + 0.5, 2))
    b.deliver([o for o in b.g.on_timer(b.clock.t + 1) if not isinstance(o, LabPlan)])
    assert len(_pos_seen(b, "ben", "amy")) == 2                # 計時器不會再送一次


def test_w5k_leaving_drops_the_pending_broadcast():
    b = _box(1)
    x0, z0 = _zone0(b)
    _move(b, "amy", x0, z0 + 0.5)
    b.clock.t += 0.02
    _move(b, "amy", x0 + 0.2, z0 + 0.5)
    for o in b.g.remove_player("amy"):
        b.run(o) if isinstance(o, LabPlan) else b.deliver([o])
    n = len(_pos_seen(b, "ben", "amy"))
    assert b.g.move_deadline() is None
    b.deliver([o for o in b.g.on_timer(b.clock.t + 1) if not isinstance(o, LabPlan)])
    assert len(_pos_seen(b, "ben", "amy")) == n


def test_w5k_moves_inside_an_encounter_are_still_ignored_and_leave_no_timer():
    b = _box(1)
    b.interact("amy")
    assert b.g.players["amy"].current is not None
    _move(b, "amy", 0.0, 0.0)
    b.clock.t += 0.01
    _move(b, "amy", 1.0, 1.0)
    assert b.g.move_deadline() is None


def test_w5k_frontier_holds_and_zone_entered_fires_once_inside_a_throttled_burst(monkeypatch):
    b = _box(1, users=("amy",))
    g = b.g
    g.opened = set()                                       # 前線是第 0 區
    fired = []
    monkeypatch.setattr(g, "direct_for", lambda p, trig, *a, **k: fired.append(trig) or [])
    z0 = g.world.zones[0]
    x = z0.entrance[0]
    b.clock.t += 1.0
    _move(b, "amy", x, z0.entrance[1])
    fired.clear()
    north = g.world.zones[1].north if len(g.world.zones) > 1 else z0.north
    for i in range(10):                                    # 0.005 秒一則、想直衝北邊
        b.clock.t += 0.005
        _move(b, "amy", x, north - 50 - i)
    p = g.players["amy"]
    fr = g.frontier(p)
    assert p.z >= g.world.zones[fr].north + 1.0 - 1e-9     # 前線照夾
    zones = [g.world.zone_of_z(z) for z in (z0.entrance[1], p.z)]
    assert fired.count("zone_entered") == (1 if zones[0] != zones[1] else 0)


def test_w5k_zone_entered_fires_once_when_a_throttled_move_crosses_a_zone(monkeypatch):
    b = _box(1, users=("amy",))
    g = b.g
    g.opened |= {"z0-boss", "z1-boss"}
    fired = []
    monkeypatch.setattr(g, "direct_for", lambda p, trig, *a, **k: fired.append((trig, g.world.zone_of_z(p.z))) or [])
    z0, z1 = g.world.zones[0], g.world.zones[1]
    x = z0.entrance[0]
    b.clock.t += 1.0
    _move(b, "amy", x, z0.north + 2.0)                     # 第 0 區北緣
    fired.clear()
    for dz in (1.5, 0.5, -0.5, -1.0, -1.5):                # 0.01 秒一則：其中一則（被節流的）跨進第 1 區
        b.clock.t += 0.01
        _move(b, "amy", x, z0.north + dz)
    assert g.world.zone_of_z(g.players["amy"].z) == z1.index
    assert fired == [("zone_entered", z1.index)]
