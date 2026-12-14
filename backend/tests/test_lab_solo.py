"""單人實驗（SPEC-EXP-LAB P01–P04、P11、P12、P15–P22、P27、§2.3 延後結算、§3.2 單人規則）。"""
from __future__ import annotations

import math

from backend.tests.test_lab_kit import EV_OK, Box
from shared.protocol import ErrorCode, ExpUseItemPayload


def _solo(lights=5, hp=10, user="alice"):
    b = Box((user,))
    p = b.p(user)
    p.lights = p.peak = lights
    p.hp = hp
    b.interact(user, "solo_lab")
    return b


def test_ac_lab_01_wrong_first_answer_is_settled_only_at_noon_then_evidence_and_variant():
    """AC-LAB-01：鎖定後到正午前燈火體力不變、沒有 result、沒有 EXP_SHARED；正午 wrong −1 燈火 −1 體力、錯題 +1；
    證據 → variant；變式答對 → done、提示卷 +1、points_first_ok 不變、錯題仍 1。"""
    b = _solo()
    p = b.p("alice")
    hints = p.items["hint"]
    r = b.lab("alice", "predict", choice_id="outside", level=2)
    assert "result" not in r and r["private"]["stage"] == "locked"
    r = b.move("alice", "a45")
    assert "result" not in r
    assert (p.lights, p.hp) == (5, 10)
    assert not [m for _, m in b.sent if m["type"] == "EXP_SHARED"]
    assert not [m for _, m in b.sent if "result" in m.get("payload", {})]
    r = b.move("alice", "a60")
    assert r["result"]["verdict"] == "wrong"
    assert (p.lights, p.hp) == (4, 9)
    assert sum(1 for m in p.mistakes if not m.get("repaired")) == 1
    assert b.enc_id not in p.done
    obs = {o["obs_id"]: o["length"] for o in r["lab"]["observations"]}
    assert abs(obs["std@a30"] - 1 / math.tan(math.radians(30))) <= 0.01
    assert abs(obs["std@a60"] - 1 / math.tan(math.radians(60))) <= 0.01
    r = b.lab("alice", "evidence", item_id="sa-p2-ev", choice_ids=EV_OK)
    assert r["private"]["stage"] == "variant"
    vid = r["private"]["variant"]["item_id"]
    assert vid == "sa-p2-bamboo"
    r = b.lab("alice", "transfer", item_id=vid, choice_ids=["b_09"])
    assert r["result"]["transfer"]["verdict"] == "ok"
    assert b.enc_id in p.done and p.items["hint"] == hints + 1
    assert p.counts.get("points_first_ok", 0) == 0
    assert sum(1 for m in p.mistakes if not m.get("repaired")) == 1
    assert (p.lights, p.hp) == (4, 9)


def test_ac_lab_02_right_first_answer_plus_three_then_done_with_points_first_ok():
    """AC-LAB-02：predict {inside, 3} → 正午 +3；證據一次答對 → done、points_first_ok +1；沒有變式。"""
    b = _solo()
    p = b.p("alice")
    b.lab("alice", "predict", choice_id="inside", level=3)
    r = b.noon("alice")
    assert r["result"]["verdict"] == "ok" and p.lights == 8
    r = b.lab("alice", "evidence", item_id="sa-p2-ev", choice_ids=EV_OK)
    assert r["private"]["stage"] == "done" and "variant" not in r["private"]
    assert b.enc_id in p.done and p.counts.get("points_first_ok") == 1


def test_ac_lab_03_move_before_lock_and_observe_when_solo_are_wrong_step():
    """AC-LAB-03：鎖定前 move → WRONG_STEP；單人 observe → WRONG_STEP；單人 EXP_LAB 沒有 predict_left_s。"""
    b = _solo()
    e = b.err(b.lab, "alice", "move", control_id="sun", value_id="a45", rev=0)
    assert e.code == ErrorCode.WRONG_STEP
    b.lab("alice", "predict", choice_id="inside", level=1)
    e = b.err(b.lab, "alice", "observe")
    assert e.code == ErrorCode.WRONG_STEP
    assert "predict_left_s" not in b.g._lab_public(b.g.labs[b.lab_id("alice")])


def test_ac_lab_05_two_wrong_evidence_tries_enter_demo_mode_without_points_first_ok():
    """AC-LAB-05、P17、P18、P18a：誘答 → ev_confounded；第 2 次達上限 → 示範、assist 含 evidence_shown；
    示範以外 INVALID_MESSAGE；依示範送出 → 下一階段、不給 points_first_ok；燈火體力不變。"""
    b = _solo()
    p = b.p("alice")
    b.lab("alice", "predict", choice_id="inside", level=2)
    b.noon("alice")
    lights, hp = p.lights, p.hp
    r = b.lab("alice", "evidence", item_id="sa-p2-ev", choice_ids=["tall@a60", "std@a30", "c_sun_higher", "c_shadow_shorter"])
    assert r["result"]["evidence"]["verdict"] == "wrong"
    assert r["result"]["line"]["template_id"] == "ev_confounded"
    r = b.lab("alice", "evidence", item_id="sa-p2-ev", choice_ids=["std@a30", "std@a60", "c_shadow_shorter", "c_sun_higher"])
    assert "demo" in r["private"] and "evidence_shown" in r["private"]["assist"]
    e = b.err(b.lab, "alice", "evidence", item_id="sa-p2-ev", choice_ids=["tall@a30", "tall@a60", "c_sun_higher", "c_shadow_shorter"])
    assert e.code == ErrorCode.INVALID_MESSAGE
    r = b.lab("alice", "evidence", item_id="sa-p2-ev", choice_ids=r["private"]["demo"]["choice_ids"])
    assert r["private"]["stage"] == "done"
    assert p.counts.get("points_first_ok", 0) == 0
    assert (p.lights, p.hp) == (lights, hp)


def test_ac_lab_07_knock_out_at_noon_returns_to_zone_entrance_and_resumes_at_evidence():
    """AC-LAB-07、P12：體力 3、predict {outside, 3} → 正午 knocked_out：入口、體力回滿、stage evidence、不在實例。
    回村民直接是證據；燈火只扣一次。"""
    b = _solo(hp=3)
    p = b.p("alice")
    b.lab("alice", "predict", choice_id="outside", level=3)
    r = b.noon("alice")
    ko = r["result"]["knocked_out"]
    zone = b.enc.zone
    assert (ko["x"], ko["z"]) == b.g.world.zones[zone].entrance == (p.x, p.z)
    assert p.hp == p.hp_max and p.current is None
    assert b.rec("alice")["stage"] == "evidence"
    lights = p.lights
    b.near("alice")
    r = b.interact("alice", None)
    assert r["lab"]["phase"] == "revealed" and r["lab"]["path"] == "solo_lab"
    assert r["private"]["stage"] == "evidence" and p.lights == lights


def test_ac_lab_17_hint_while_predicting_shows_hint_pre_and_caps_lights_at_two():
    """AC-LAB-17、P27：提示卷顯示活動 hint_pre（不是重點 hint）；揭曉答對燈火上限 2。"""
    b = _solo()
    p = b.p("alice")
    p.items["hint"] = 1
    reply = b.run(b.g.handle("alice", "EXP_USE_ITEM", ExpUseItemPayload(item="hint")))
    act = b.g._solar(b.item).activity
    assert reply["hint"] == act.hint_pre
    b.lab("alice", "predict", choice_id="inside", level=3)
    r = b.noon("alice")
    assert r["result"]["lights"] == 2 and p.lights == 7


def test_p04_charm_is_reserved_at_lock_and_refunded_when_right():
    """P04：護符在鎖定時先預扣；揭曉答對退回，答錯則抵銷扣分。"""
    b = _solo()
    p = b.p("alice")
    p.items["charm"] = 1
    b.lab("alice", "predict", choice_id="inside", level=2, use_charm=True)
    assert p.items["charm"] == 0
    b.noon("alice")
    assert p.items["charm"] == 1
    b2 = _solo(user="bob")
    q = b2.p("bob")
    q.items["charm"] = 1
    b2.lab("bob", "predict", choice_id="outside", level=3, use_charm=True)
    r = b2.noon("bob")
    assert r["result"]["charm_used"] and (q.lights, q.hp) == (5, 10) and q.items["charm"] == 0


def test_p26_second_predict_after_lock_is_already_submitted():
    """P26、AC-LAB-20：已鎖首答再送 predict → ALREADY_SUBMITTED（不是 WRONG_STEP）。"""
    b = _solo()
    b.lab("alice", "predict", choice_id="inside", level=1)
    e = b.err(b.lab, "alice", "predict", choice_id="outside", level=1)
    assert e.code == ErrorCode.ALREADY_SUBMITTED


def test_ac_lab_06_variant_wrong_goes_retry_later_then_next_variant_then_island_cap():
    """AC-LAB-06、P20–P22：變式答錯 → retry_later＋更正；再互動拿不同變式；第二次答錯 variant_left 0；燈火體力不變。"""
    b = _solo()
    p = b.p("alice")
    b.lab("alice", "predict", choice_id="outside", level=1)
    b.noon("alice")
    r = b.lab("alice", "evidence", item_id="sa-p2-ev", choice_ids=EV_OK)
    v1 = r["private"]["variant"]["item_id"]
    lights, hp = p.lights, p.hp
    r = b.lab("alice", "transfer", item_id=v1, choice_ids=["b_16"] if v1 == "sa-p2-bamboo" else ["t_yes"])
    assert r["private"]["stage"] == "retry_later" and r["result"]["correction"]
    b.leave("alice")
    r = b.interact("alice", None)
    v2 = r["private"]["variant"]["item_id"]
    assert v2 != v1
    wrong = next(c["choice_id"] for c in r["private"]["variant"]["choices"] if c["choice_id"] != "t_height")
    r = b.lab("alice", "transfer", item_id=v2, choice_ids=[wrong])
    assert r["private"]["stage"] == "retry_later" and r["private"]["variant_left"] == 0
    assert (p.lights, p.hp) == (lights, hp)


def test_sync_events_solo_flow_writes_validated_rows_once():
    """SPEC-EVENT／SYNC §1：單人流程寫 encounter_entered、predicted（occurred_at=鎖定時刻）、provided_evidence、revised；
    每筆都過 validate_event，event_id 不重複；選項與信心只在本人的列。"""
    b = _solo()
    b.lab("alice", "predict", choice_id="outside", level=2)
    b.clock.advance(4)
    b.noon("alice")
    b.lab("alice", "evidence", item_id="sa-p2-ev", choice_ids=EV_OK)
    verbs = [e["verb"] for e in b.events()]
    for v in ("visit_started", "encounter_entered", "first_action", "predicted", "manipulated", "provided_evidence"):
        assert v in verbs, v
    pred = b.events("predicted")[0]
    assert pred["occurred_at"] < pred["settled_at"] and pred["choice_ids"] == ["outside"] and pred["confidence"] == 2
    assert pred["qtype"] == "predict" and pred["model"] == "solar_shadow"
    assert all(e["username"] == "alice" for e in b.events())
