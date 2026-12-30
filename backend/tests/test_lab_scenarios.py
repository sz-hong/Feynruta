"""SPEC-EXP-LAB §5 多人情境 (a)、(b)、(c)、(d)（時間軸照規格表，注入時鐘，不睡眠）。"""
from __future__ import annotations

import json

from backend.tests.test_lab_kit import Box
from shared.protocol import ErrorCode


def _start(users, lights=None):
    b = Box(users)
    for u in users:
        b.p(u).lights = b.p(u).peak = 5 if lights is None else lights
    b.g.shared_total = 40 - 0
    b.interact(users[0], "group_lab")
    lab_id = b.lab_id(users[0])
    for u in users[1:]:
        b.lab(u, "join", lab_id=lab_id)
    b.clock.advance(5)
    b.lab(users[0], "start")
    return b, lab_id


def _scenario_a():
    """§5.1 到第 24 秒：甲第 12 秒放旗 inside/2，第 15 秒斷線；乙第 24 秒 outside/1 → operate、乙是控制者。"""
    b, lab_id = _start(("amy", "ben"))
    b.clock.advance(7)
    b.lab("amy", "predict", choice_id="inside", level=2)
    b.clock.advance(3)
    b.deliver(b.g.on_disconnect("amy"))
    b.clock.advance(9)
    r = b.lab("ben", "predict", choice_id="outside", level=1)
    return b, lab_id, r


def test_ac_lab_20_scenario_a_branch_i_settles_both_once_and_reconnect_sees_evidence():
    """AC-LAB-20、§5.1 分支 (i)：第 24 秒乙是控制者；第 30 秒甲 7、乙 5、EXP_SHARED 一則 42；
    甲第 40 秒重連第一則私人訊息已是 evidence 與 verdict ok；新 action_id 的 predict → ALREADY_SUBMITTED；燈火仍 7。"""
    b, lab_id, r = _scenario_a()
    assert r["lab"]["phase"] == "operate" and r["lab"]["controls"]["sun"]["holder"] == "ben"
    ben_labs = json.dumps(b.got("ben", "EXP_LAB"))
    assert '"choice_id"' not in ben_labs and '"level"' not in ben_labs
    b.clock.advance(3)
    b.move("ben", "a45")
    b.clock.advance(3)
    b.clear_sent()
    b.move("ben", "a60")
    amy, ben = b.p("amy"), b.p("ben")
    assert (amy.lights, ben.lights, ben.hp) == (7, 5, 10)
    assert b.g.shared_total == 42
    assert [m["payload"]["total"] for m in b.got("ben", "EXP_SHARED")] == [42]
    b.clock.advance(10)
    b.clear_sent()
    b.deliver(b.g.on_reconnect("amy"))
    first_private = next(m for m in b.got("amy") if m["type"] == "EXP_STATE")
    assert first_private["payload"]["private"]["stage"] == "evidence"
    assert first_private["payload"]["private"]["result"]["verdict"] == "ok"
    e = b.err(b.lab, "amy", "predict", choice_id="inside", level=2)
    assert e.code == ErrorCode.ALREADY_SUBMITTED
    assert amy.lights == 7


def test_ac_lab_21_scenario_a_branch_ii_grace_expired_save_keeps_evidence_and_resumes_solo():
    """AC-LAB-21、§5.1 分支 (ii)、P23：第 75 秒存檔燈火 7、pending.stage evidence；回同場次 EXP_INTERACT →
    phase revealed、path solo_lab；燈火與日誌筆數不變。"""
    b, lab_id, _ = _scenario_a()
    b.noon("ben")
    b.clock.advance(45)
    b.deliver(b.g.on_grace_expired("amy"))
    b.tick()
    saves = dict(b.g.take_saves())
    st = saves["amy"]
    assert st["lights"] == 7
    pend = next(iter(st["eai_v1"]["pending"].values()))
    assert pend[b.item]["stage"] == "evidence"
    logs = len(st["log"])
    b.clock.advance(125)
    b.add("amy", st)
    r = b.interact("amy", None)
    assert r["lab"]["phase"] == "revealed" and r["lab"]["path"] == "solo_lab"
    assert b.p("amy").lights == 7 and len(b.p("amy").log) == logs


def test_ac_lab_22_scenario_a_branch_iii_departed_first_answer_settles_into_the_save_once():
    """AC-LAB-22、§5.1 分支 (iii)、SYNC 延後結算：甲離島時存檔燈火 5、pending locked；第 80 秒揭曉後
    同一筆交易寫甲的存檔燈火 7、日誌一筆；EXP_SHARED 只推一則。"""
    b, lab_id, _ = _scenario_a()
    b.clock.advance(51)
    b.deliver(b.g.on_grace_expired("amy"))
    b.tick()
    st = dict(b.g.take_saves())["amy"]
    assert st["lights"] == 5
    assert next(iter(st["eai_v1"]["pending"].values()))[b.item]["stage"] == "locked"
    b.clock.advance(5)
    b.clear_sent()
    b.noon("ben")
    tx = b.txs[-1]
    amy_saves = [s for u, s in tx.saves if u == "amy"]
    assert amy_saves and amy_saves[-1]["lights"] == 7 and len(amy_saves[-1]["log"]) == 1
    assert len(b.got("ben", "EXP_SHARED")) == 1
    assert "amy" not in b.g._gone


def _scenario_b():
    """§5.2：甲第 5 秒鎖定、乙第 10 秒鎖定 → operate，控制給甲。"""
    b, lab_id = _start(("amy", "ben"))
    b.lab("amy", "predict", choice_id="inside", level=2)
    b.clock.advance(5)
    b.lab("ben", "predict", choice_id="inside", level=1)
    return b, lab_id


def test_ac_lab_23_scenario_b1_idle_take_then_stale_then_single_settlement():
    """AC-LAB-23、§5.2 (b1)：第 26 秒 BUSY；第 27 秒前沒有閒置推送；第 30 秒乙接手；第 31 秒甲 STALE_REVISION；
    第 33 秒揭曉一次結算。"""
    b, lab_id = _scenario_b()
    b.clock.advance(2)
    b.move("amy", "a45")
    rev = b.rev("amy")
    b.clear_sent()
    b.tick(14)
    e = b.err(b.lab, "ben", "take", control_id="sun", rev=rev)
    assert e.code == ErrorCode.BUSY
    b.tick(1)
    assert b.sent == []
    b.tick(3)
    b.lab("ben", "take", control_id="sun", rev=rev)
    b.clock.advance(1)
    e = b.err(b.lab, "amy", "move", control_id="sun", value_id="a60", rev=rev)
    assert e.code == ErrorCode.STALE_REVISION and e.detail["rev"] == rev + 1
    b.clock.advance(2)
    b.move("ben", "a60")
    assert len(b.events("predicted")) == 2 and b.g.labs[lab_id].phase == "revealed"


def test_ac_lab_24_scenario_b2_noon_any_after_45_seconds_bypasses_holder_not_rev():
    """AC-LAB-24、L14、§5.2 (b2)：T−1 乙的正午 move → NOT_YOUR_TURN；T 兩人收到 noon_any；乙舊 rev → STALE_REVISION，
    以新 rev 重送 → 揭曉，只結算一次。"""
    b, lab_id = _scenario_b()
    t0 = b.g.labs[lab_id].operate_since
    for t in range(8):                          # 甲每 5 秒在 15°、30°、45° 間來回，idle 一直 < 15 秒
        b.tick(5)
        cur = b.g.labs[lab_id].value_id
        b.move("amy", "a45" if cur == "a30" else "a30")
    b.tick(t0 + 44 - b.clock.t)
    assert not b.g.labs[lab_id].noon_any
    e = b.err(b.lab, "ben", "move", control_id="sun", value_id="a60", rev=b.rev("ben"))
    assert e.code == ErrorCode.NOT_YOUR_TURN
    b.clear_sent()
    b.tick(1)
    assert all(any(m["payload"]["lab"]["controls"]["sun"]["noon_any"] for m in b.got(u, "EXP_LAB")) for u in ("amy", "ben"))
    stale = b.rev("ben")
    b.move("amy", "a30" if b.g.labs[lab_id].value_id != "a30" else "a45")
    e = b.err(b.lab, "ben", "move", control_id="sun", value_id="a60", rev=stale)
    assert e.code == ErrorCode.STALE_REVISION
    b.move("ben", "a60")
    assert len(b.events("predicted")) == 2


def test_ac_lab_25_scenario_b3_both_leave_close_settles_each_once():
    """AC-LAB-25、L15、§5.2 (b3)：甲第 20 秒 leave（departed），乙第 25 秒斷線，寬限期滿前仍 operate；期滿 closed，
    兩人各一筆首答結算，甲收到 stage evidence；EXP_SCENE.labs 不再有此組；EXP_SHARED 一則。"""
    b, lab_id = _scenario_b()
    b.clock.advance(10)
    r = b.leave("amy")
    assert b.rec("amy")["stage"] == "locked"
    b.clock.advance(5)
    b.deliver(b.g.on_disconnect("ben"))
    b.tick(59)
    assert b.g.labs[lab_id].phase == "operate"
    b.clock.advance(1)
    b.clear_sent()
    b.deliver(b.g.on_grace_expired("ben"))
    b.tick()
    assert lab_id not in b.g.labs
    assert b.rec("amy")["stage"] == "evidence"
    assert len(b.events("predicted")) == 2
    assert len(b.got("amy", "EXP_SHARED")) == 1
    assert any(m["payload"]["private"]["stage"] == "evidence" for m in b.got("amy", "EXP_STATE"))
    assert all(x["lab_id"] != lab_id for x in b.g.labs_public())
    del r


def test_ac_lab_26_scenario_c_outsider_unaffected_observer_seen_solution_one_shared():
    """AC-LAB-26、§5.3：三人一組（甲乙鎖定、丙觀摩），丁在外；揭曉時一則 EXP_SHARED 為甲乙合計；
    丙燈火體力錯題不變、assist 含 seen_solution；丁沒收到 EXP_LAB。"""
    b, lab_id = _start(("amy", "ben", "cal"))
    b.add("dee")
    b.p("dee").x += 30
    b.lab("amy", "predict", choice_id="inside", level=2)
    b.lab("ben", "predict", choice_id="inside", level=2)
    cal = b.p("cal")
    before = (cal.lights, cal.hp, len(cal.mistakes))
    b.lab("cal", "observe")
    assert b.g.labs[lab_id].holder == "amy"
    total = b.g.shared_total
    b.clear_sent()
    b.noon("amy")
    assert b.g.shared_total - total == 4 and len(b.got("dee", "EXP_SHARED")) == 1
    assert (cal.lights, cal.hp, len(cal.mistakes)) == before and "seen_solution" in b.rec("cal")["assist"]
    assert not b.got("dee", "EXP_LAB")


def test_ac_lab_27_scenario_d_holder_disconnects_two_take_one_wins_one_transaction():
    """AC-LAB-27、§5.4：四人一組，控制者斷線 → holder null；兩人同 rev take → 一人成功、一人 STALE_REVISION；
    揭曉一筆交易四筆結算、一則 EXP_SHARED；丙之後離開不影響乙、丁。"""
    users = ("amy", "ben", "cal", "dee")
    b, lab_id = _start(users)
    for u in users:
        b.lab(u, "predict", choice_id="inside", level=1)
    b.deliver(b.g.on_disconnect("amy"))
    assert b.g.labs[lab_id].holder is None
    rev = b.rev("ben")
    b.lab("ben", "take", control_id="sun", rev=rev)
    e = b.err(b.lab, "dee", "take", control_id="sun", rev=rev)
    assert e.code == ErrorCode.STALE_REVISION
    b.clear_sent()
    n = len(b.txs)
    b.noon("ben")
    settle_tx = b.txs[-1]
    assert len([r for r in settle_tx.evidence if r["verb"] == "predicted"]) == 4 and len(b.txs) == n + 2
    assert len(b.got("ben", "EXP_SHARED")) == 1
    b.leave("cal")
    assert b.g.labs[lab_id].phase == "revealed" and {"ben", "dee"} <= set(b.g.labs[lab_id].members)
