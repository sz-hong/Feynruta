"""W5m 隱私（SPEC-EXP-LAB §2.5 閘門、expedition §EXP_MOVE 節流）：離組凍結的人，被節流的位置不論由計時器
或本人下一個動作之前送出，都不能送到閘門還開著的原組成員；場外的人照常收到最新位置。"""
from __future__ import annotations

from backend.game.expedition.game import MOVE_INTERVAL
from backend.game.plan import LabPlan
from backend.tests.test_lab_kit import Box
from shared.protocol import EmptyPayload, ExpMovePayload


def _frozen_amy():
    """amy、ben 同組 predict；amy 鎖定後離組（凍結位置），ben 還在 predicting → 閘門開著。eve 在場外。"""
    b = Box(("amy", "ben", "eve"))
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
    frozen = (round(b.p("amy").x, 2), round(b.p("amy").z, 2))
    return b, lab, frozen


def _move(b, user, dx):
    p = b.p(user)
    _, outs = b.g.handle(user, "EXP_MOVE", ExpMovePayload(x=p.x + dx, z=p.z, heading=0))
    b.deliver(outs)


def _amy_pos(b, user):
    return [(m["payload"]["x"], m["payload"]["z"]) for m in b.got(user, "EXP_PLAYERS") if m["payload"]["user"] == "amy"]


def _deliver_timer(b):
    for it in b.g.on_timer(b.clock.t):
        if isinstance(it, LabPlan):
            b.run(it)
        else:
            b.deliver([it])


def test_w5m_p1_throttled_position_of_a_frozen_mover_is_not_flushed_to_the_group_by_the_timer():
    b, lab, frozen = _frozen_amy()
    b.clock.advance(1)
    b.clear_sent()
    _move(b, "amy", 2)                       # 立即送出（閘門擋 ben）
    b.clock.advance(MOVE_INTERVAL / 5)
    _move(b, "amy", 2)                       # 節流：待送
    assert "amy" in b.g.move_due
    b.clock.advance(MOVE_INTERVAL)
    _deliver_timer(b)
    assert b.g._gate_active(b.g.labs[lab])
    assert _amy_pos(b, "ben") == [], "frozen mover leaked to the group"
    assert _amy_pos(b, "eve")[-1] == (round(b.p("amy").x, 2), round(b.p("amy").z, 2))


def test_w5m_p1_pending_position_flushed_before_the_movers_next_action_skips_the_group():
    b, lab, frozen = _frozen_amy()
    b.clock.advance(1)
    _move(b, "amy", 2)
    b.clock.advance(MOVE_INTERVAL / 5)
    b.clear_sent()
    _move(b, "amy", 2)
    assert "amy" in b.g.move_due
    reply, outs = b.g.handle("amy", "EXP_LOG", EmptyPayload())
    b.deliver(outs)
    assert "amy" not in b.g.move_due
    assert _amy_pos(b, "ben") == [], "frozen mover leaked to the group"
    assert _amy_pos(b, "eve")[-1] == (round(b.p("amy").x, 2), round(b.p("amy").z, 2))


def test_w5m_p1_group_gets_the_newest_position_when_the_gate_closes():
    b, lab, frozen = _frozen_amy()
    b.clock.advance(1)
    _move(b, "amy", 2)
    b.clock.advance(MOVE_INTERVAL / 5)
    _move(b, "amy", 2)
    b.clock.advance(MOVE_INTERVAL)
    _deliver_timer(b)
    b.clear_sent()
    b.lab("ben", "predict", choice_id="inside", level=1)       # 最後一位鎖定 → 閘門關
    assert not b.g._gate_active(b.g.labs.get(lab))
    assert _amy_pos(b, "ben")[-1] == (round(b.p("amy").x, 2), round(b.p("amy").z, 2))
