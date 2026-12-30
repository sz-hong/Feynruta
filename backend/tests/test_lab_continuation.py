"""離組續做（SPEC-EXP-LAB P09、P24、P30、P31、§2.5 收尾點 ①–④ 與發布閘門；情境 (e)）。"""
from __future__ import annotations

import json

from backend.tests.test_lab_kit import EV_OK, Box
from shared.protocol import ErrorCode, ExpChatPayload, ExpInteractPayload


def _e(users=("amy", "ben", "cal"), amy_choice="inside", amy_level=2, others_lock=True):
    """§5.5：L1 operate（若 others_lock），甲鎖定後 leave。回傳 (box, L1)。"""
    b = Box(users)
    for u in users:
        b.p(u).lights = b.p(u).peak = 5
    b.interact(users[0], "group_lab")
    l1 = b.lab_id(users[0])
    for u in users[1:]:
        b.lab(u, "join", lab_id=l1)
    b.lab(users[0], "start")
    b.lab("amy", "predict", choice_id=amy_choice, level=amy_level)
    if others_lock:
        for u in users[1:]:
            b.lab(u, "predict", choice_id="inside", level=1)
    b.clock.advance(20)
    return b, l1


def _ben_noon(b):
    """甲離組時控制立即釋出（L12）；乙接手後轉到正午。"""
    b.lab("ben", "take", control_id="sun", rev=b.rev("ben"))
    return b.noon("ben")


def _shared(b, u):
    return [m["payload"]["total"] for m in b.got(u, "EXP_SHARED")]


def test_ac_lab_28_personal_continuation_reveals_early_and_holds_shared_until_leave():
    """AC-LAB-28、P24、P30、P31：甲第 30 秒取得續做實例（continues=甲的 attempt_id、holder 甲），再送 predict →
    ALREADY_SUBMITTED；第 33 秒 P30 只送甲；第 45 秒離開恰一則 EXP_SHARED（甲的貢獻）；
    第 600 秒 L1 揭曉的 EXP_SHARED 不含甲；甲燈火與日誌各一次；乙丙的訊息不含甲的選項。"""
    b, l1 = _e()
    att = b.rec("amy")["attempt_id"]
    r = b.leave("amy")
    assert b.rec("amy")["stage"] == "locked" and "amy" in b.g.labs[l1].departed
    b.clock.advance(10)
    b.clear_sent()
    r = b.interact("amy", None)
    s1 = r["lab"]
    assert s1["path"] == "solo_lab" and s1["phase"] == "operate" and s1["continues"] == att
    assert s1["controls"]["sun"]["holder"] == "amy"
    assert b.got("ben") == [m for m in b.got("ben") if m["type"] == "EXP_SCENE"]
    e = b.err(b.lab, "amy", "predict", choice_id="outside", level=1)
    assert e.code == ErrorCode.ALREADY_SUBMITTED
    b.clock.advance(3)
    total = b.g.shared_total
    r = b.noon("amy")
    assert r["result"]["verdict"] == "ok" and b.p("amy").lights == 7
    assert b.g.shared_total == total and not b.got("ben", "EXP_SHARED")
    assert [m["type"] for m in b.got("ben")] in ([], ["EXP_SCENE"]) or all(
        m["type"] == "EXP_SCENE" for m in b.got("ben"))
    b.lab("amy", "evidence", item_id="sa-p2-ev", choice_ids=EV_OK)
    b.clock.advance(12)
    b.clear_sent()
    b.leave("amy")
    assert _shared(b, "ben") == [total + 2] and b.g.shared_total == total + 2
    assert b.p("amy").current is None
    b.clock.advance(555)
    b.clear_sent()
    _ben_noon(b)
    assert _shared(b, "ben") == [total + 2 + 2]          # 只有乙丙各 +1
    assert b.p("amy").lights == 7 and len([e for e in b.events("predicted") if e["username"] == "amy"]) == 1
    for u in ("ben", "cal"):
        assert '"choice_id": "inside", "level": 2' not in json.dumps(b.got(u))


def test_ac_lab_32_knocked_out_continuer_returns_to_entrance_only_when_leaving():
    """AC-LAB-32、§5.5 (e1)：體力歸零時結果卡帶提示、位置不變；第 34–44 秒對別的村民 BUSY；
    第 45 秒離開：入口、體力回滿、EXP_SHARED 沒有正增量就不推；原組揭曉時甲不再變動。"""
    b, l1 = _e(amy_choice="outside", amy_level=3)
    b.p("amy").hp = 3
    b.leave("amy")
    b.clock.advance(10)
    b.interact("amy", None)
    b.clock.advance(3)
    r = b.noon("amy")
    amy = b.p("amy")
    assert amy.hp == 0 and r["result"].get("notice_knock")
    pos = (amy.x, amy.z)
    other = next(e for e in b.g.world.encounters.values() if e.kind == "villager" and e.encounter_id != b.enc_id
                 and e.zone == b.enc.zone)
    e = b.err(lambda: b.g.handle("amy", "EXP_INTERACT", ExpInteractPayload(encounter_id=other.encounter_id)))
    assert e.code == ErrorCode.BUSY and (amy.x, amy.z) == pos
    b.clock.advance(12)
    b.leave("amy")
    assert (amy.x, amy.z) == b.g.world.zones[b.enc.zone].entrance and amy.hp == amy.hp_max
    snap = (amy.x, amy.z, amy.hp, amy.lights)
    _ben_noon(b)
    assert (amy.x, amy.z, amy.hp, amy.lights) == snap


def test_ac_lab_33_staying_inside_publishes_after_hold_timeout_without_moving():
    """AC-LAB-33、§5.5 (e2)、收尾點 ④：第 152 秒沒有 EXP_SHARED；第 153 秒恰一則；甲位置不變；之後離開不再推送；
    原組之後揭曉不含甲。"""
    b, l1 = _e()
    b.leave("amy")
    b.clock.advance(10)
    b.interact("amy", None)
    b.clock.advance(3)
    b.noon("amy")
    amy = b.p("amy")
    pos = (amy.x, amy.z)
    total = b.g.shared_total
    b.clear_sent()
    b.tick(119)
    assert not b.got("ben", "EXP_SHARED")
    b.tick(1)
    assert _shared(b, "ben") == [total + 2] and (amy.x, amy.z) == pos
    b.clear_sent()
    b.leave("amy")
    assert not b.got("ben", "EXP_SHARED")
    _ben_noon(b)
    assert _shared(b, "ben") == [total + 4]


def test_ac_lab_34_ii_grace_expiry_after_p30_saves_entrance_and_publishes_once():
    """AC-LAB-34 (ii)、§5.5 (e3)、收尾點 ③：P30 後斷線，寬限期滿 → 同一筆交易存檔（體力歸零寫成入口、回滿）
    並推一則 EXP_SHARED；甲的燈火、日誌、全島增量各一次。"""
    b, l1 = _e(amy_choice="outside", amy_level=1)
    b.leave("amy")
    b.clock.advance(10)
    b.interact("amy", None)
    b.noon("amy")
    b.p("amy").hp = 0
    b.g._rec(b.p("amy"), b.item)["knock_pending"] = True
    b.deliver(b.g.on_disconnect("amy"))
    total = b.g.shared_total
    b.clock.advance(60)
    b.clear_sent()
    b.deliver(b.g.on_grace_expired("amy"))
    b.tick()
    saves = dict(b.g.take_saves())
    st = saves["amy"]
    zone = b.enc.zone
    assert (st["x"], st["z"]) == tuple(round(v, 2) for v in b.g.world.zones[zone].entrance) and st["hp"] >= 10
    assert b.g.shared_total == total                      # outside/1 → 0 燈火，沒有正增量
    _ben_noon(b)
    assert len([e for e in b.events("predicted") if e["username"] == "amy"]) == 1


def test_ac_lab_37_gate_holds_shared_and_position_while_original_group_predicts():
    """AC-LAB-37、§2.5 發布閘門、§5.5 (e6) A 版：甲第 3 秒鎖定、第 4 秒離組、第 8 秒 P30 +2；第 12 秒離開。
    第 8–24 秒乙、丁收不到 EXP_SHARED、甲的新位置；丁重連快照 shared 不含 +2、甲位置為凍結值、chat 空。
    第 25 秒全員表態 → 恰一則 EXP_SHARED、所有人收到甲目前位置；丙（觀摩）assist 含 peer。"""
    users = ("amy", "ben", "cal", "dee")
    b = Box(users)
    b.interact("amy", "group_lab")
    l1 = b.lab_id("amy")
    for u in users[1:]:
        b.lab(u, "join", lab_id=l1)
    b.lab("amy", "start")
    b.clock.advance(3)
    b.lab("amy", "predict", choice_id="inside", level=2)
    b.clock.advance(1)
    b.leave("amy")
    frozen = (round(b.p("amy").x, 2), round(b.p("amy").z, 2))
    b.clock.advance(2)
    b.lab("cal", "observe")
    b.clock.advance(2)
    total = b.g.shared_total
    b.clear_sent()
    b.interact("amy", None)
    r = b.noon("amy")
    assert r["result"]["lights"] == 2 and b.g.labs[l1].phase == "predict"
    b.clock.advance(2)
    b.deliver(b.g.on_disconnect("dee"))
    b.clock.advance(2)
    b.leave("amy")
    b.p("amy").x += 3
    b.deliver([b.g._broadcast_pos(b.p("amy"))])
    _, outs = b.g.handle("amy", "EXP_CHAT", ExpChatPayload(text="amy-leak"))
    b.deliver(outs)
    for u in ("ben", "cal"):
        assert not b.got(u, "EXP_SHARED") and not [m for m in b.got(u, "EXP_PLAYERS") if m["payload"]["user"] == "amy"]
        assert "amy-leak" not in json.dumps(b.got(u))
    assert b.g.shared_total == total
    b.clock.advance(8)
    b.deliver(b.g.on_reconnect("dee"))
    world = b.got("dee", "EXP_WORLD")[-1]["payload"]
    assert world["shared"]["total"] == total and world["chat"] == []
    amy_seen = next(q for q in world["players"] if q["user"] == "amy")
    assert (amy_seen["x"], amy_seen["z"]) == frozen
    b.clock.advance(4)
    b.lab("dee", "predict", choice_id="inside", level=1)
    b.clock.advance(1)
    b.clear_sent()
    b.lab("ben", "predict", choice_id="inside", level=1)
    for u in ("ben", "cal", "dee"):
        assert _shared(b, u) == [total + 2]
        assert any(m["payload"]["user"] == "amy" for m in b.got(u, "EXP_PLAYERS"))
    assert "peer" in b.rec("cal")["assist"]
    assert '"choice_id": "inside", "level": 2' not in json.dumps([m for u, m in b.sent if u != "amy"])


def test_ac_lab_36_e5_both_orders_count_amy_once():
    """AC-LAB-36、§5.5 (e5)：甲按離開與原組轉到正午同一輪。原組先：一則 EXP_SHARED 含甲（收尾點 ①）；
    甲先：兩則，甲的貢獻只在第一則。兩種順序甲的燈火、日誌、全島貢獻各一次。"""
    for order in ("group_first", "amy_first"):
        b, l1 = _e()
        b.leave("amy")
        b.clock.advance(10)
        b.interact("amy", None)
        b.noon("amy")
        total = b.g.shared_total
        b.clear_sent()
        if order == "group_first":
            _ben_noon(b)
            b.leave("amy")
            assert _shared(b, "ben") == [total + 2 + 2]
        else:
            b.leave("amy")
            _ben_noon(b)
            assert _shared(b, "ben") == [total + 2, total + 4]
        amy = b.p("amy")
        assert amy.lights == 7 and amy.current is None
        assert len([e for e in b.events("predicted") if e["username"] == "amy"]) == 1
        assert len([x for x in amy.log if x["encounter_id"] == b.enc_id]) == 1


def test_ac_lab_34_iii_restart_applies_held_zone_contribution_once():
    """AC-LAB-34 (iii)：P30 後 Hub 重建（新場次）再登島：個人結算保留，pending.shared_hold 只套用一次，再登島不重複。"""
    b, l1 = _e()
    b.leave("amy")
    b.clock.advance(10)
    b.interact("amy", None)
    b.noon("amy")
    st = b.p("amy").save()
    assert next(iter(st["eai_v1"]["pending"].values()))[b.item]["shared_hold"]["lights"] == 2
    zone = b.enc.zone
    before = st["zone_lights"].get(str(zone), 0)
    c = Box(("zed",), session_id=8)
    c.add("amy", st)
    amy = c.p("amy")
    assert amy.lights == 7 and amy.zone_lights.get(zone, 0) == before + 2
    st2 = amy.save()
    d = Box(("zed",), session_id=9)
    d.add("amy", st2)
    assert d.p("amy").zone_lights.get(zone, 0) == before + 2
