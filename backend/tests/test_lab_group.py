"""多人組（SPEC-EXP-LAB L01–L20、§3.3 控制、§3.5 隔離、§3.6 占用）。"""
from __future__ import annotations

import json

from backend.tests.test_lab_kit import EV_OK, Box
from shared.protocol import ErrorCode, ExpChatPayload


def _group(users=("amy", "ben"), start=True):
    b = Box(users)
    b.interact(users[0], "group_lab")
    lab_id = b.lab_id(users[0])
    for u in users[1:]:
        b.clock.advance(1)
        b.lab(u, "join", lab_id=lab_id)
    if start:
        b.lab(users[0], "start")
    return b, lab_id


def _shared(b, user):
    return [m for m in b.got(user, "EXP_SHARED")]


def test_ac_lab_09_window_timeout_turns_undecided_into_observers_or_closes_empty_group():
    """AC-LAB-09、P06、L06：T−1 仍 predicting；T 時未表態者 observing、燈火體力不變、組進 operate；
    無人鎖定的組 T 時 closed，兩人回 idle、無 seen_solution、EXP_SCENE.labs 不再有。"""
    b, lab_id = _group()
    b.clock.advance(5)
    b.lab("amy", "predict", choice_id="inside", level=2)
    ben = b.p("ben")
    before = (ben.lights, ben.hp)
    b.tick(30 - 5 - 1)
    assert b.rec("ben")["stage"] == "predicting"
    b.tick(1)
    assert b.rec("ben")["stage"] == "observing" and (ben.lights, ben.hp) == before
    assert b.g.labs[lab_id].phase == "operate"

    c, lab2 = _group(("cat", "dan"))
    c.tick(31)
    assert lab2 not in c.g.labs
    for u in ("cat", "dan"):
        r = c.rec(u)
        assert r["stage"] == "idle" and "seen_solution" not in r.get("assist", [])
        assert c.p(u).current is None
    scene = [m for _, m in c.sent if m["type"] == "EXP_SCENE"][-1]
    assert scene["payload"]["labs"] == []


def test_ac_lab_10_group_caps_at_four_and_fifth_can_open_solo_no_busy_marker():
    """AC-LAB-10、L02、§3.6：四人一組；第五人 BUSY，再開單人成功；EXP_WORLD.busy 沒有這位村民、labs 2 筆。"""
    b, lab_id = _group(("a1", "a2", "a3", "a4"), start=False)
    b.add("a5")
    e = b.err(b.interact, "a5", "group_lab")
    assert e.code == ErrorCode.BUSY
    b.interact("a5", "solo_lab")
    solo = b.lab_id("a5")
    assert solo != lab_id and len(b.g.labs[lab_id].members) == 4
    for u in ("a1", "a2", "a3", "a4"):
        assert solo not in json.dumps(b.got(u, "EXP_LAB"))
    assert b.enc_id not in b.g.busy
    assert len(b.g.labs_public()) == 2


def test_ac_lab_11_join_after_start_is_busy_and_outsider_never_gets_exp_lab():
    """AC-LAB-11、L03：start 後 join → BUSY；揭曉後丁可建新組；丁從未收到原組的 EXP_LAB。"""
    b, lab_id = _group()
    b.add("dee")
    e = b.err(b.lab, "dee", "join", lab_id=lab_id)
    assert e.code == ErrorCode.BUSY
    b.lab("amy", "predict", choice_id="inside", level=1)
    b.lab("ben", "predict", choice_id="inside", level=1)
    b.noon(b.g.labs[lab_id].holder)
    b.interact("dee", "group_lab")
    assert lab_id not in json.dumps(b.got("dee", "EXP_LAB"))


def test_ac_lab_12_take_after_idle_then_stale_revision_then_not_your_turn():
    """AC-LAB-12、L11、L13、§3.3：閒置 T−1 take → BUSY；T → 成功 rev+1；甲舊 rev → STALE_REVISION {sun, rev}；
    甲新 rev → NOT_YOUR_TURN。"""
    b, lab_id = _group()
    b.lab("amy", "predict", choice_id="inside", level=1)
    b.lab("ben", "predict", choice_id="inside", level=1)
    assert b.g.labs[lab_id].holder == "amy"
    b.move("amy", "a45")
    old = b.g.labs[lab_id].rev
    b.clock.advance(14)
    e = b.err(b.lab, "ben", "take", control_id="sun", rev=old)
    assert e.code == ErrorCode.BUSY
    b.clock.advance(1)
    r = b.lab("ben", "take", control_id="sun", rev=old)
    assert r["lab"]["controls"]["sun"]["holder"] == "ben" and b.g.labs[lab_id].rev == old + 1
    e = b.err(b.lab, "amy", "move", control_id="sun", value_id="a30", rev=old)
    assert e.code == ErrorCode.STALE_REVISION and e.detail == {"control_id": "sun", "rev": old + 1}
    assert b.g.labs[lab_id].value_id == "a45"
    e = b.err(b.lab, "amy", "move", control_id="sun", value_id="a30", rev=old + 1)
    assert e.code == ErrorCode.NOT_YOUR_TURN


def test_ac_lab_13_isolation_canary_choice_never_reaches_teammate_and_chat_is_held():
    """AC-LAB-13、§3.5、AC-EAI-13e：甲的選項、信心只在甲的訊息；揭曉前甲的 EXP_CHAT 乙收不到、丙收得到；
    丙的聊天揭曉前不送乙，揭曉的 EXP_LAB 附有該則；members[] 只有 user, status, online。"""
    b, lab_id = _group()
    b.add("cal")
    b.clear_sent()
    b.lab("amy", "predict", choice_id="outside", level=3, action_id="CANARYamy1")
    for u, text in (("amy", "amy-says-hi"), ("cal", "cal-says-hi")):
        b.clock.advance(1)
        _, outs = b.g.handle(u, "EXP_CHAT", ExpChatPayload(text=text))
        b.deliver(outs)
    ben_msgs = json.dumps(b.got("ben"))
    assert "CANARYamy1" not in ben_msgs and '"choice_id": "outside", "level"' not in ben_msgs and "amy-says-hi" not in ben_msgs and "cal-says-hi" not in ben_msgs
    assert "amy-says-hi" in json.dumps(b.got("cal"))
    for m in b.got("ben", "EXP_LAB"):
        for mem in m["payload"]["lab"]["members"]:
            assert set(mem) == {"user", "status", "online"}
    r = b.lab("ben", "predict", choice_id="inside", level=1)
    r = b.noon("amy")
    reveal = [m for m in b.got("ben", "EXP_LAB") if m["payload"]["lab"]["phase"] == "revealed"][-1]
    assert any(c["text"] == "cal-says-hi" for c in reveal["payload"]["lab"]["chat"])
    for u in ("ben", "cal"):
        dumped = json.dumps(b.got(u))
        assert "CANARYamy1" not in dumped and '"choice_id": "outside", "level"' not in dumped
    assert '"choice_id": "outside", "level"' in json.dumps(b.got("amy")) or b.private("amy")["locked"]


def test_ac_lab_14_one_exp_shared_with_the_sum_of_positive_gains():
    """AC-LAB-14、L16、§2.3：兩人都會得燈火 → 揭曉時每位在線島民恰一則 EXP_SHARED，增量為兩人正增量之和。"""
    b, lab_id = _group()
    b.add("cal")
    b.lab("amy", "predict", choice_id="inside", level=3)
    b.lab("ben", "predict", choice_id="inside", level=2)
    total = b.g.shared_total
    b.clear_sent()
    b.noon("amy")
    for u in ("amy", "ben", "cal"):
        assert len(_shared(b, u)) == 1
    assert b.g.shared_total - total == 5
    assert len(b.events("predicted")) == 2


def test_ac_lab_16_three_instances_on_one_villager_each_member_gets_only_its_own():
    """AC-LAB-16：甲、乙各單人，丙丁一組；三個實例並存；每人只收自己實例的 EXP_LAB；EXP_SCENE.labs 3 筆、欄位固定。"""
    b = Box(("amy", "ben", "cal", "dan"))
    b.interact("amy", "solo_lab")
    b.interact("ben", "solo_lab")
    b.interact("cal", "group_lab")
    b.lab("dan", "join", lab_id=b.lab_id("cal"))
    labs = b.g.labs_public()
    assert len(labs) == 3
    assert all(set(x) == {"lab_id", "encounter_id", "path", "members", "joinable"} for x in labs)
    for u in ("amy", "ben", "cal", "dan"):
        mine = b.lab_id(u)
        for m in b.got(u, "EXP_LAB"):
            assert m["payload"]["lab"]["lab_id"] == mine


def test_ac_lab_08_observer_sees_solution_without_reward_then_solo_capped_at_two():
    """AC-LAB-08、P13：乙 observe；揭曉時乙燈火體力 done 錯題不變、assist 含 seen_solution；
    乙改開單人 predict {inside, 3} 正午 +2（上限）、points_first_ok 不變。"""
    b, lab_id = _group()
    b.lab("amy", "predict", choice_id="inside", level=1)
    ben = b.p("ben")
    before = (ben.lights, ben.hp, set(ben.done), len(ben.mistakes))
    b.lab("ben", "observe")
    b.noon("amy")
    assert (ben.lights, ben.hp, set(ben.done), len(ben.mistakes)) == before
    assert "seen_solution" in b.rec("ben")["assist"]
    assert b.events("revealed") and {e["revealed_as"] for e in b.events("revealed")} == {"locked", "observing"}
    b.leave("ben")
    b.interact("ben", "solo_lab")
    b.lab("ben", "predict", choice_id="inside", level=3)
    r = b.noon("ben")
    assert r["result"]["lights"] == 2
    b.lab("ben", "evidence", item_id="sa-p2-ev", choice_ids=EV_OK)
    assert ben.counts.get("points_first_ok", 0) == 0


def test_ac_lab_30_start_opens_fifteen_seconds_after_second_join_and_initiator_moves():
    """AC-LAB-30、L04、L05：第二人加入時 open_in_ms 15000；T−1 NOT_YOUR_TURN、T 成功；發起人離開改為下一位；
    人數回到 1 時 open_in_ms null、重新加入重新起算。"""
    b = Box(("amy", "ben", "cal"))
    b.interact("amy", "group_lab")
    lab_id = b.lab_id("amy")
    b.clock.advance(2)
    r = b.lab("ben", "join", lab_id=lab_id)
    assert r["lab"]["start"]["open_in_ms"] == 15000
    b.clock.advance(2)
    b.lab("cal", "join", lab_id=lab_id)
    b.clock.advance(12)
    e = b.err(b.lab, "ben", "start", lab_id=lab_id)
    assert e.code == ErrorCode.NOT_YOUR_TURN
    b.clock.advance(1)
    r = b.lab("ben", "start", lab_id=lab_id)
    assert r["lab"]["phase"] == "predict"
    e = b.err(b.lab, "cal", "start", lab_id=lab_id)
    assert e.code == ErrorCode.WRONG_STEP

    c = Box(("amy", "ben", "dan"))
    c.interact("amy", "group_lab")
    lab2 = c.lab_id("amy")
    c.clock.advance(1)
    c.lab("ben", "join", lab_id=lab2)
    c.lab("amy", "leave", lab_id=lab2)
    assert c.g.labs[lab2].initiator == "ben"
    assert c.g._lab_public(c.g.labs[lab2])["start"]["open_in_ms"] is None
    c.clock.advance(5)
    r = c.lab("dan", "join", lab_id=lab2)
    assert r["lab"]["start"]["open_in_ms"] == 15000


def test_l12_disconnect_releases_holder_and_keeps_membership():
    """L07、L12、P08：控制者斷線 → holder 立即 null、rev +1；仍是組員（離線）。重連先收 EXP_WORLD → EXP_LAB → EXP_STATE。"""
    b, lab_id = _group()
    b.lab("amy", "predict", choice_id="inside", level=1)
    b.lab("ben", "predict", choice_id="inside", level=1)
    lab = b.g.labs[lab_id]
    rev = lab.rev
    b.deliver(b.g.on_disconnect("amy"))
    assert lab.holder is None and lab.rev == rev + 1 and "amy" in lab.members
    b.clear_sent()
    b.deliver(b.g.on_reconnect("amy"))
    types = [m["type"] for m in b.got("amy")]
    assert types[:3] == ["EXP_WORLD", "EXP_LAB", "EXP_STATE"]
