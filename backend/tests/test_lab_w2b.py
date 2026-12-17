"""W2b 補件：SYNC §2.6 結算交易內寫 lesson_attempts、AC-SYNC-43、文字版探針（AC-LAB-31）、effect_id 套用時機，
以及 AC-LAB-34 (i)、AC-LAB-35 (e4)、AC-LAB-18、AC-SYNC-33 的專屬測試。"""
from __future__ import annotations

import asyncio
import json
import random
from datetime import datetime, timedelta, timezone

from backend.game.plan import LabPlan
from backend.tests.test_lab_kit import EV_OK, PACK, Box, Clock, FakeTx
from shared.protocol import (ErrorCode, ExpAnswerPayload, ExpEncounterPayload, ExpInteractPayload, ExpLabPayload,
                             ExpMovePayload)

UTC = timezone.utc
T0 = datetime(2026, 11, 30, 8, 0, tzinfo=UTC)          # Box 的牆鐘從 12/01 08:00 起算：錯題在 D1 窗口內
EFFECT = "builder-awning"


def _lesson(b, lid=11, user="amy"):
    f = b.g._item_fields(b.item)
    return {"id": lid, "username": user, "pack_id": PACK.pack_id, "concept_id": f["concept_id"],
            "point_id": f["point_id"], "created_at": T0, "due_d1": T0 + timedelta(hours=16),
            "due_d7": T0 + timedelta(days=7), "d1_end": T0 + timedelta(days=7), "d1_done": False, "resolved_at": None}


def _ctx(b, user="amy", lid=11, attempts=None):
    b.g.learning_ctx[user] = {"history": [{"marker": 1}], "due_points": [], "lessons": [_lesson(b, lid, user)],
                              "attempts_by_lesson": {lid: list(attempts or [])}}
    return b.g.learning_ctx[user]


def _calls(tx, name):
    return [a for n, a, _ in tx.other if n == name]


def _all_calls(b, name):
    return [(i, a) for i, tx in enumerate(b.txs) for n, a, _ in tx.other if n == name]


# ====================================================================== C1：SYNC §2.6 結算交易內寫 lesson_attempts

def test_sync_2_6_solo_settlement_writes_the_lesson_attempt_in_the_settlement_transaction_and_updates_cache():
    """SYNC §2.6（W2 技術主管補）、data-model §2.1：合格的 predicted 在同一筆結算交易內寫 lesson_attempts
    (L, 1, d1, success)、更新 lesson_book 快取、複習 XP +4；套用後記憶體快取有這筆嘗試；之後的交易不再寫。"""
    b = Box(("amy",))
    ctx = _ctx(b)
    b.interact("amy", "solo_lab")
    b.lab("amy", "predict", choice_id="inside", level=2)
    att = b.rec("amy")["attempt_id"]
    b.noon("amy")
    tx = b.txs[-1]
    assert [r["verb"] for r in tx.evidence].count("predicted") == 1
    (a,) = _calls(tx, "add_lesson_attempt")
    assert a[:4] == (11, 1, "d1", True) and a[5:8] == ("expedition", f"{att}:predicted:1", 4)
    assert any("UPDATE lesson_book" in c[0] and c[1][-1] == 11 for c in _calls(tx, "execute"))
    assert ("amy", 7, 4, "review") in _calls(tx, "add_xp")
    assert [x["source_key"] for x in ctx["attempts_by_lesson"][11]] == [f"{att}:predicted:1"]
    assert ctx["lessons"][0]["d1_done"] and ctx["history"] == [{"marker": 1}]
    b.lab("amy", "evidence", item_id="sa-p2-ev", choice_ids=EV_OK)
    b.tick(5)
    assert len(_all_calls(b, "add_lesson_attempt")) == 1


def test_sync_2_6_wrong_first_answer_writes_failed_attempt_without_review_xp():
    """SYNC §2.6、data-model §2.1：D1 窗口內答錯 → (L, 1, d1, False)、XP 0（不呼叫 add_xp review）。"""
    b = Box(("amy",))
    _ctx(b)
    b.interact("amy", "solo_lab")
    b.lab("amy", "predict", choice_id="outside", level=1)
    b.noon("amy")
    tx = b.txs[-1]
    (a,) = _calls(tx, "add_lesson_attempt")
    assert a[:4] == (11, 1, "d1", False) and a[7] == 0
    assert not [c for c in _calls(tx, "add_xp") if c[3] == "review"]


def test_sync_2_6_no_cache_means_no_lesson_writes_and_assisted_answers_do_not_qualify():
    """SYNC §2.6、SPEC-EXP-LEARN §4.3：沒有快取（Hub 尚未載入）不寫；用了提示卷的首答（assistance hint）不合格。"""
    b = Box(("amy", "ben"))
    _ctx(b, "ben", lid=12)
    for u in ("amy", "ben"):
        b.interact(u, "solo_lab")
    b.p("ben").items["hint"] = 1
    b.run(b.g.handle("ben", "EXP_USE_ITEM", __import__("shared.protocol", fromlist=["x"]).ExpUseItemPayload(item="hint")))
    for u in ("amy", "ben"):
        b.lab(u, "predict", choice_id="inside", level=2)
        b.noon(u)
    assert _all_calls(b, "add_lesson_attempt") == []


def test_sync_2_6_reload_learning_refreshes_cache_and_replanned_writes_skip_the_taken_round():
    """SYNC §2.6：Conflict 時 Hub 先 await game.reload_learning(user)（= await learning_loader(user)），再重新規劃一次。
    重讀後同一輪已有每日一橋的嘗試 → 重做的 writes 不寫 lesson_attempts、不發複習 XP；證據照寫。沒有 loader 時 no-op。"""
    b = Box(("amy",))
    ctx = _ctx(b)
    asyncio.run(b.g.reload_learning("amy"))                       # learning_loader 未設定：不動快取
    assert b.g.learning_ctx["amy"] is ctx and len(ctx["lessons"]) == 1
    b.interact("amy", "solo_lab")
    b.lab("amy", "predict", choice_id="inside", level=2)
    b.move("amy", "a45")
    plan = b.g.handle("amy", "EXP_LAB", ExpLabPayload(lab_id=b.lab_id("amy"), action_id="noon-1", action="move",
                                                       control_id="sun", value_id="a60", rev=b.rev("amy")))
    assert isinstance(plan, LabPlan)
    tx1 = FakeTx()
    plan.writes(tx1)
    assert len(_calls(tx1, "add_lesson_attempt")) == 1           # 第一次：撞到 Conflict（模擬，整筆回滾）
    daily = {"lesson_id": 11, "round_no": 1, "window": "d1", "success": 1, "xp": 4, "source": "daily",
             "source_key": "7:amy:d2"}
    calls = []

    async def loader(user):                                       # Hub 的 learning_loader（R4）：回傳新的整份快取
        calls.append(user)
        return {"history": [{"marker": 2}], "due_points": set(), "lessons": [{**_lesson(b), "d1_done": True}],
                "attempts_by_lesson": {11: [daily]}}
    b.g.learning_loader = loader
    asyncio.run(b.g.reload_learning("amy"))
    assert calls == ["amy"] and b.g.learning_ctx["amy"]["history"] == [{"marker": 2}]
    for replan in (plan, b.g.handle("amy", "EXP_LAB", ExpLabPayload(   # 同一份 plan 重跑 writes 或 Hub 重新規劃都一樣
            lab_id=b.lab_id("amy"), action_id="noon-1", action="move", control_id="sun", value_id="a60",
            rev=b.rev("amy")))):
        tx2 = FakeTx()
        replan.writes(tx2)
        assert _calls(tx2, "add_lesson_attempt") == [] and not [c for c in _calls(tx2, "add_xp") if c[3] == "review"]
        assert [r["verb"] for r in tx2.evidence].count("predicted") == 1
    plan = replan
    plan.apply()
    b.deliver(plan.outbound())
    assert b.g.learning_ctx["amy"]["attempts_by_lesson"][11] == [daily]


def test_sync_2_6_scenario_a_iii_departed_player_settled_after_report_gets_the_attempt():
    """SYNC §2.6（Q5）、SPEC-EXP-LAB 情境 (a)(iii)：甲離島、報告已交出後原組才揭曉 → 甲的 lesson_attempts 寫在
    那筆結算交易（record_report 不再為這些事件寫）。"""
    from backend.tests.test_lab_scenarios import _scenario_a
    b, lab_id, _ = _scenario_a()
    ctx = _ctx(b, "amy")
    att = b.rec("amy")["attempt_id"]
    b.clock.advance(51)
    b.deliver(b.g.on_grace_expired("amy"))
    b.tick()
    reports = dict(b.g.take_reports())
    assert "amy" in reports and not [e for e in reports["amy"]["events"] if e["verb"] == "predicted"]
    b.clock.advance(5)
    b.noon("ben")
    tx = b.txs[-1]
    assert [r["username"] for r in tx.evidence if r["verb"] == "predicted"].count("amy") == 1
    (a,) = _calls(tx, "add_lesson_attempt")
    assert a[0] == 11 and a[6] == f"{att}:predicted:1"
    assert ("amy", 7, 4, "review") in _calls(tx, "add_xp")
    assert len(ctx["attempts_by_lesson"][11]) == 1


def test_sync_2_6_text_route_answered_attempt_is_written_with_its_answered_row():
    """SYNC §2.6：文字入口的 answered（P25）在寫入它的那筆交易內一併寫 lesson_attempts（source_key = answered）。"""
    b = Box(("amy",))
    _ctx(b)
    b.interact("amy", None)
    cur = b.p("amy").current
    att = cur["attempt_id"]
    reply, outs = b.g.handle("amy", "EXP_ANSWER", ExpAnswerPayload(
        encounter_id=b.enc_id, answer=cur["key"]["answer_card"]["content"], level=2))
    b.deliver(outs)
    assert reply["result"]["verdict"] == "ok"
    b.tick()
    rows = [(i, r) for i, tx in enumerate(b.txs) for r in tx.evidence if r["verb"] == "answered"]
    assert len(rows) == 1
    calls = _all_calls(b, "add_lesson_attempt")
    assert len(calls) == 1 and calls[0][0] == rows[0][0] and calls[0][1][6] == f"{att}:answered:1"


# ====================================================================== C2：AC-SYNC-43

def test_ac_sync_43_gate_hides_plus_two_from_everyone_but_outsider_sees_new_coordinates():
    """AC-SYNC-43、SPEC-EXP-LAB §2.5：甲乙丁同組 predict；甲鎖後離組、P30 +2、離開實例走到別處；乙 predicting；
    丁斷線。丁窗口內重連：shared 不含 +2、甲座標為離組當下、沒有 boss_ready。場外戊同一時刻快照：甲新座標、
    但不含 +2。乙鎖定使預測關閉的同一步：乙、丁各恰一則 EXP_SHARED 與甲的新位置；訊息不含甲的 choice/level/verdict。"""
    users = ("amy", "ben", "dee", "eve")
    b = Box(users)
    zone = b.enc.zone
    for u in users:
        b.p(u).zone_lights[zone] = 0
    b.p("amy").zone_lights[zone] = 4
    eve = b.p("eve")
    eve.x, eve.z = b.enc.x + 30, b.enc.z + 30
    b.interact("amy", "group_lab")
    l1 = b.lab_id("amy")
    for u in ("ben", "dee"):
        b.lab(u, "join", lab_id=l1)
    b.lab("amy", "start")
    b.clock.advance(2)
    b.lab("amy", "predict", choice_id="inside", level=2)
    b.deliver(b.g.on_disconnect("dee"))
    b.leave("amy")
    frozen = (round(b.p("amy").x, 2), round(b.p("amy").z, 2))
    total = b.g.shared_total
    b.clear_sent()
    b.interact("amy", None)
    r = b.noon("amy")
    assert r["result"]["lights"] == 2
    b.leave("amy")
    _, outs = b.g.handle("amy", "EXP_MOVE", ExpMovePayload(x=frozen[0] + 4, z=frozen[1], heading=0))
    b.deliver(outs)
    new = (round(b.p("amy").x, 2), round(b.p("amy").z, 2))
    assert new != frozen and b.g.labs[l1].phase == "predict"
    b.clock.advance(3)
    b.deliver(b.g.on_reconnect("dee"))
    b.deliver(b.g.on_disconnect("eve"))
    b.deliver(b.g.on_reconnect("eve"))
    for u, pos in (("dee", frozen), ("eve", new)):
        world = b.got(u, "EXP_WORLD")[-1]["payload"]
        assert world["shared"]["total"] == total, u
        seen = next(q for q in world["players"] if q["user"] == "amy")
        assert (seen["x"], seen["z"]) == pos, u
    for u in ("ben", "dee", "eve"):
        assert not b.got(u, "EXP_SHARED")
        assert not any(m["payload"]["boss_ready"].get(zone) or m["payload"]["boss_ready"].get(str(zone))
                       for m in b.got(u, "EXP_STATE"))
    b.lab("dee", "observe")
    b.clear_sent()
    b.lab("ben", "predict", choice_id="inside", level=1)
    for u in ("ben", "dee"):
        assert [m["payload"]["total"] for m in b.got(u, "EXP_SHARED")] == [total + 2]
        assert [(m["payload"]["x"], m["payload"]["z"]) for m in b.got(u, "EXP_PLAYERS")
                if m["payload"]["user"] == "amy"] == [new]
    leak = json.dumps([m for u, m in b.sent if u != "amy"])
    assert '"choice_id": "inside", "level": 2' not in leak and '"verdict"' not in json.dumps(
        [m for u, m in b.sent if u in ("dee", "eve") and m["type"] != "EXP_STATE"])


# ====================================================================== C3：文字版探針（AC-LAB-31）

def _text_ok(b, user):
    b.near(user)
    b.interact(user, None)
    cur = b.p(user).current
    reply, outs = b.g.handle(user, "EXP_ANSWER", ExpAnswerPayload(
        encounter_id=b.enc_id, answer=cur["key"]["answer_card"]["content"], level=2))
    b.deliver(outs)
    assert reply["result"]["verdict"] == "ok"
    return cur["attempt_id"]


def test_ac_lab_31_text_version_probe_opens_solo_instance_without_new_attempt_and_scores_nothing():
    """AC-LAB-31（文字版）、SPEC-EXP-LAB 探針的文字版入口：文字首答 done 後 private.probe 出現；EXP_INTERACT
    path solo_lab 開單人實例，stage 仍 done、attempt_id 不變；predict 帶 use_charm → INVALID_MESSAGE；
    predict {choice_id, level} 作答 → probe_offered{answered} + predicted，不改燈火、體力、錯題、variant_left。
    乙同樣入口直接離開 → probe_offered{skipped}。之後再開 → ALREADY_SUBMITTED（每人每島每重點一次）。"""
    b = Box(("amy", "ben"))
    att = _text_ok(b, "amy")
    b.leave("amy") if b.p("amy").current else None
    st = b.got("amy", "EXP_STATE")[-1]["payload"]                        # 原回饋卡：private.probe
    assert st["private"]["probe"]["item_id"] == "sa-p2-probe-mast"
    amy = b.p("amy")
    snap = (amy.lights, amy.hp, len(amy.mistakes), b.rec("amy")["variant_left"])
    r = b.interact("amy", "solo_lab")
    assert r["lab"]["path"] == "solo_lab" and r["lab"]["phase"] == "revealed"
    assert r["private"]["stage"] == "done" and r["private"]["attempt_id"] == att
    assert r["private"]["probe"]["item_id"] == "sa-p2-probe-mast"
    e = b.err(b.lab, "amy", "predict", choice_id="m_a", level=2, use_charm=True)
    assert e.code == ErrorCode.INVALID_MESSAGE
    r = b.lab("amy", "predict", choice_id="m_a", level=2)
    assert r["result"]["probe"]["verdict"] == "ok"
    assert (amy.lights, amy.hp, len(amy.mistakes), b.rec("amy")["variant_left"]) == snap
    assert b.rec("amy")["attempt_id"] == att and b.rec("amy")["stage"] == "done"
    b.leave("amy")
    _text_ok(b, "ben")
    b.leave("ben") if b.p("ben").current else None
    b.interact("ben", "solo_lab")
    b.leave("ben")
    po = sorted((e["username"], e["probe_outcome"], e["item_id"]) for e in b.events("probe_offered"))
    assert po == [("amy", "answered", "sa-p2-probe-mast"), ("ben", "skipped", "sa-p2-probe-mast")]
    probe_pred = [e for e in b.events("predicted") if e["item_id"] == "sa-p2-probe-mast"]
    assert len(probe_pred) == 1 and probe_pred[0]["username"] == "amy" and probe_pred[0]["assistance"] == []
    for u in ("amy", "ben"):
        e = b.err(b.interact, u, "solo_lab")
        assert e.code == ErrorCode.ALREADY_SUBMITTED


# ====================================================================== C4：effect_id

def _scene_effects(b, user):
    return [m["payload"]["effects"] for m in b.got(user, "EXP_SCENE")]


def test_sync_s1_effect_id_applies_once_with_the_first_positive_publish_and_marks_one_evidence_row():
    """SYNC §1 effect_id 套用時機：單人結算第一次發布正的全島燈火 → 同一筆交易加入 game.effects、推
    EXP_SCENE.effects、該筆證據的 effect_id 欄。第二位再答對不重複套用；答錯（無正增量）不套用。"""
    b = Box(("amy", "ben", "cal"))
    b.interact("cal", "solo_lab")
    b.lab("cal", "predict", choice_id="outside", level=1)
    b.noon("cal")
    assert b.g.effects == [] and not [r for tx in b.txs for r in tx.evidence if r.get("effect_id")]
    b.clear_sent()
    b.interact("amy", "solo_lab")
    b.lab("amy", "predict", choice_id="inside", level=2)
    b.noon("amy")
    n = len(b.txs) - 1                                    # 結算（轉到正午）那一筆
    assert b.g.effects == [EFFECT]
    marked = [(i, r) for i, tx in enumerate(b.txs) for r in tx.evidence if r.get("effect_id")]
    assert [(i, r["verb"], r["username"], r["effect_id"]) for i, r in marked] == [(n, "predicted", "amy", EFFECT)]
    assert EFFECT in _scene_effects(b, "ben")[-1] and b.got("ben", "EXP_SHARED")
    b.interact("ben", "solo_lab")
    b.lab("ben", "predict", choice_id="inside", level=2)
    b.noon("ben")
    assert b.g.effects == [EFFECT]
    assert len([r for tx in b.txs for r in tx.evidence if r.get("effect_id")]) == 1
    b.add("zed")
    world = b.got("zed", "EXP_WORLD")[-1]["payload"]
    assert world["effects"] == [EFFECT]


def test_sync_s1_effect_waits_for_the_held_contribution_to_be_published():
    """SYNC §1、SPEC-EXP-LAB §2.5：P30 的 +2 暫緩時不套用效果；甲離開實例（收尾點 ②）發布時才套用，
    寫在那筆交易的 encounter_left 列。"""
    from backend.tests.test_lab_continuation import _e
    b, l1 = _e()
    b.leave("amy")
    b.clock.advance(10)
    b.interact("amy", None)
    b.noon("amy")
    assert b.g.effects == [] and not [r for tx in b.txs for r in tx.evidence if r.get("effect_id")]
    b.clear_sent()
    b.leave("amy")
    assert b.g.effects == [EFFECT] and EFFECT in _scene_effects(b, "ben")[-1]
    marked = [r for r in b.txs[-1].evidence if r.get("effect_id")]
    assert [(r["verb"], r["username"]) for r in marked] == [("encounter_left", "amy")]


# ====================================================================== B：AC-LAB-34 (i)

def test_ac_lab_34_i_reconnect_within_grace_returns_to_s1_with_the_same_notice_and_nothing_published():
    """AC-LAB-34 (i)、§5.5 (e3)：P30 後第 35 秒斷線、第 50 秒重連 → 第一則帶 private 的訊息即 stage evidence 與
    相同提示（NOTICE_HOLD），仍在 S1；尚未推送 EXP_SHARED；之後離開才推一則。"""
    from backend.tests.test_lab_continuation import _e, _shared
    b, l1 = _e()
    b.leave("amy")
    b.clock.advance(10)
    b.interact("amy", None)
    s1 = b.lab_id("amy")
    r = b.noon("amy")
    notice = r["result"]["notice"]
    priv_notices = b.private("amy").get("notices")
    total = b.g.shared_total
    b.clock.advance(2)
    b.deliver(b.g.on_disconnect("amy"))
    b.clock.advance(15)
    b.clear_sent()
    b.deliver(b.g.on_reconnect("amy"))
    first = next(m for m in b.got("amy") if isinstance(m.get("payload"), dict) and m["payload"].get("private"))
    pv = first["payload"]["private"]
    assert pv["stage"] == "evidence" and pv["result"]["notice"] == notice and pv.get("notices") == priv_notices
    assert b.lab_id("amy") == s1 and b.g.shared_total == total
    assert not [m for _, m in b.sent if m["type"] == "EXP_SHARED"]
    b.leave("amy")
    assert _shared(b, "ben") == [total + 2]


# ====================================================================== B：AC-LAB-35 (e4)

def _e4(ben_choice="outside", ben_level=3):
    users = ("amy", "ben", "cal", "dee")
    b = Box(users)
    zone = b.enc.zone
    for u in users:
        q = b.p(u)
        q.lights = q.peak = 5
        q.zone_lights[zone] = 0
    b.p("amy").zone_lights[zone] = 4                     # 門檻比目前值高 2
    b.p("ben").hp = 3
    b.interact("amy", "group_lab")
    l1 = b.lab_id("amy")
    for u in users[1:]:
        b.lab(u, "join", lab_id=l1)
    b.lab("amy", "start")
    b.lab("amy", "predict", choice_id="inside", level=2)
    b.lab("ben", "predict", choice_id=ben_choice, level=ben_level)
    for u in ("cal", "dee"):
        b.lab(u, "predict", choice_id="inside", level=1)
    assert b.g.labs[l1].phase == "operate" and b.g.labs[l1].holder == "amy"
    return b, l1, zone


def _other_villager(b):
    return next(e for e in b.g.world.encounters.values() if e.kind == "villager" and e.encounter_id != b.enc_id
                and e.zone == b.enc.zone)


def _ready_flips(b, user, zone):
    vals = [m["payload"]["boss_ready"].get(zone, m["payload"]["boss_ready"].get(str(zone)))
            for m in b.got(user, "EXP_STATE")]
    return sum(1 for a, c in zip([False] + vals, vals) if c and not a)


def test_ac_lab_35_e4_two_leave_one_idles_one_operates_two_shared_one_gate():
    """AC-LAB-35、§5.5 (e4)：甲 12 秒、乙 13 秒離組；丙 14 秒 take；甲 20 秒 S1 +2；乙 22 秒 S2 答錯體力 0；
    丁 29 秒 take；甲 35 秒離開 → 第 1 則 EXP_SHARED（+2）、boss_ready 一次，甲可對別的村民 EXP_INTERACT；
    乙 40 秒回入口、體力回滿、不推 EXP_SHARED、可接任務；丁 150 秒正午 → 第 2 則（只含丙丁）；甲乙不受影響。"""
    for ben_choice, ben_level in (("outside", 3), ("inside", 1)):
        b, l1, zone = _e4(ben_choice, ben_level)
        total = b.g.shared_total
        b.clear_sent()
        b.clock.advance(2)
        b.leave("amy")
        b.clock.advance(1)
        b.leave("ben")
        b.clock.advance(1)
        b.lab("cal", "take", control_id="sun", rev=b.rev("cal"))
        b.clock.advance(6)
        b.interact("amy", None)
        assert b.noon("amy")["result"]["lights"] == 2
        b.clock.advance(2)
        b.interact("ben", None)
        rb = b.noon("ben")
        assert rb["result"].get("leave_notice")                         # 對錯都有同一個離開按鈕
        if ben_choice == "outside":
            assert b.p("ben").hp == 0 and rb["result"].get("notice_knock")
        b.clock.advance(7)
        b.lab("dee", "take", control_id="sun", rev=b.rev("dee"))
        assert not [m for _, m in b.sent if m["type"] == "EXP_SHARED"]
        b.clock.advance(6)
        b.leave("amy")
        assert [m["payload"]["total"] for m in b.got("cal", "EXP_SHARED")] == [total + 2]
        assert _ready_flips(b, "cal", zone) == 1
        other = _other_villager(b)
        b.p("amy").x, b.p("amy").z = other.x, other.z + 1
        reply, _ = b.g.handle("amy", "EXP_INTERACT", ExpInteractPayload(encounter_id=other.encounter_id))
        assert reply["encounter"]["encounter_id"] == other.encounter_id
        b.leave("amy")
        b.clock.advance(5)
        b.leave("ben")
        ben = b.p("ben")
        ben_gain = 0 if ben_choice == "outside" else 1
        if ben_choice == "outside":                     # 乙無正增量，不推 EXP_SHARED
            assert (ben.x, ben.z) == b.g.world.zones[zone].entrance and ben.hp == ben.hp_max
            assert [m["payload"]["total"] for m in b.got("cal", "EXP_SHARED")] == [total + 2]
        else:                                           # 另測乙答對：同一個按鈕、同一時機；乙的 +1 在離開時發布一次
            assert [m["payload"]["total"] for m in b.got("cal", "EXP_SHARED")] == [total + 2, total + 3]
        b.p("ben").x, b.p("ben").z = other.x, other.z + 1
        reply, _ = b.g.handle("ben", "EXP_INTERACT", ExpInteractPayload(encounter_id=other.encounter_id))
        assert reply["encounter"]["encounter_id"] == other.encounter_id
        b.leave("ben")
        snap = {u: (b.p(u).x, b.p(u).z, b.p(u).hp, b.p(u).lights) for u in ("amy", "ben")}
        b.clock.advance(15)
        b.move("dee", "a45")
        b.clock.advance(80)
        b.move("dee", "a30")
        b.clock.advance(15)
        b.noon("dee")
        assert [m["payload"]["total"] for m in b.got("cal", "EXP_SHARED")][-1] == total + 2 + ben_gain + 2
        assert len(b.got("cal", "EXP_SHARED")) == 2 + ben_gain
        assert _ready_flips(b, "cal", zone) == 1
        assert {u: (b.p(u).x, b.p(u).z, b.p(u).hp, b.p(u).lights) for u in ("amy", "ben")} == snap
        for u in ("amy", "ben", "cal", "dee"):
            assert len([e for e in b.events("predicted") if e["username"] == u]) == 1


# ====================================================================== B：AC-LAB-18

def _lines(obj, path=""):
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == "line" and v:
                yield v
            else:
                yield from _lines(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _lines(v)


def test_ac_lab_18_each_feedback_event_has_at_most_one_template_line_and_pre_reveal_lines_never_spoil():
    """AC-LAB-18、SPEC-PACK §1.2：單人走完全程（答錯 → 證據 → 變式）。每個回饋至多一句、都帶主題包的
    template_id；揭曉前送出的台詞都是 after_reveal_only: false、不含 spoiler_terms；提示卷 hint_pre 也不含。"""
    b = Box(("amy",))
    act = next(a for _, a in PACK.activities() if a.item_id == b.item)
    by_tid = {ln.template_id: ln for ln in act.lines}
    spoilers = list(act.spoiler_terms)
    b.interact("amy", "solo_lab")
    b.p("amy").items["hint"] = 1
    hint_reply = b.run(b.g.handle("amy", "EXP_USE_ITEM", __import__("shared.protocol", fromlist=["x"]).ExpUseItemPayload(item="hint")))
    pre = [b.lab("amy", "predict", choice_id="outside", level=2), b.move("amy", "a45"), hint_reply]
    pre_sent = [m for _, m in b.sent]
    post = [b.move("amy", "a60"), b.lab("amy", "evidence", item_id="sa-p2-ev", choice_ids=EV_OK)]
    vid = b.private("amy")["variant"]["item_id"]
    post.append(b.lab("amy", "transfer", item_id=vid, choice_ids=["b_16"]))
    for r in pre + post:
        for res in (r.get("result"), (r.get("private") or {}).get("result")):
            if isinstance(res, dict):
                assert not isinstance(res.get("line"), list)
    pre_lines = list(_lines(pre)) + list(_lines(pre_sent))
    all_lines = pre_lines + list(_lines(post)) + list(_lines([m for _, m in b.sent]))
    assert pre_lines and len({ln["template_id"] for ln in all_lines}) >= 3
    for ln in all_lines:
        assert ln["template_id"] in by_tid and ln["text"] == by_tid[ln["template_id"]].text
    for ln in pre_lines:
        assert by_tid[ln["template_id"]].after_reveal_only is False
        assert not [t for t in spoilers if t in ln["text"]], ln
    assert not [t for t in spoilers if t in act.hint_pre]
    hint_text = json.dumps(hint_reply, ensure_ascii=False)
    assert act.hint_pre in hint_text and not [t for t in spoilers if t in act.hint_pre]


# ====================================================================== B：AC-SYNC-33

def test_ac_sync_33_general_room_battle_pushes_shared_immediately_and_lists_last_per_player():
    """AC-SYNC-33：一般房、同 AC-SYNC-32 的操作：甲先答對（信心 3）時立即有 EXP_SHARED、total 增加；
    battle.last 逐人列出（含甲）、沒有 last_damage。"""
    from backend.game.expedition.game import ExpeditionGame
    g = ExpeditionGame(PACK, "amy", rng=random.Random(0), clock=Clock())
    for u in ("amy", "ben"):
        g.add_player(u)
    boss = g.world.encounters["z0-boss"]
    g.opened.discard("z0-boss")
    for u in ("amy", "ben"):
        q = g.players[u]
        q.x, q.z = boss.x, boss.z + 1
        q.zone_lights[0] = 6
    for u in ("amy", "ben"):
        g.handle(u, "EXP_INTERACT", ExpInteractPayload(encounter_id="z0-boss"))
    assert "z0-boss" in g.battles
    total = g.shared_total
    amy = g.players["amy"]
    amy.current["level"] = 3
    res, outs = g._apply(amy, amy.current, "ok", {})
    shared = [o.message for o in outs if o.message["type"] == "EXP_SHARED"]
    assert len(shared) == 1 and shared[0]["payload"]["total"] > total and g.shared_total > total
    assert "last_damage" not in res["battle"]
    ben = g.players["ben"]
    ben.current["level"] = 1
    res, outs = g._apply(ben, ben.current, "ok", {})
    battles = [o.message["payload"]["battle"] for o in outs if o.message["type"] == "EXP_BATTLE"] + [res["battle"]]
    assert any({x["user"] for x in bt["last"]} == {"amy", "ben"} for bt in battles)
    try:
        g.handle("amy", "EXP_RALLY_SKIP", ExpEncounterPayload(encounter_id="z0-boss"))
    except Exception as exc:                                  # 一般房沒有「先不參戰」
        assert getattr(exc, "code", None) == ErrorCode.WRONG_STEP


# ====================================================================== C（客戶端審查補）：probe_available、idle_limit_ms

def _text(b, user, ok: bool, level=2):
    b.near(user)
    b.interact(user, None)
    cur = b.p(user).current
    text = cur["key"]["answer_card"]["content"] if ok else "我不知道"
    reply, outs = b.g.handle(user, "EXP_ANSWER", ExpAnswerPayload(encounter_id=b.enc_id, answer=text, level=level))
    b.deliver(outs)
    return reply["result"]


def test_protocol_text_route_result_carries_probe_available_for_done_and_retry_later_only_once():
    """SPEC-PROTO（客戶端審查補）、SPEC-EXP-LAB §2.4：擴充房文字入口的結果帶 probe_available（只給作答者）：
    這次作答走到 done 或 retry_later 且這座島這個重點的探針還沒提供過 → true；走到 variant → false；
    探針已提供過（終身一次）→ false。一般房不帶。"""
    b = Box(("amy", "ben", "cal"))
    r = _text(b, "amy", ok=True)
    assert r["probe_available"] is True and b.rec("amy")["stage"] == "done"
    r = _text(b, "ben", ok=False)
    assert r["probe_available"] is False and b.rec("ben")["stage"] == "variant"
    s = b.g._solar(b.item)
    b.g._rec(b.p("cal"), b.item)["seen_variants"] = list(s.variants)          # 沒有變式可出 → retry_later
    r = _text(b, "cal", ok=False)
    assert b.rec("cal")["stage"] == "retry_later" and r["probe_available"] is True
    assert "probe_available" not in json.dumps([m for u, m in b.sent if u not in ("amy", "ben", "cal")])
    seen = b.p("amy").save()                                                    # 換島：終身一次，不再提供
    d = Box(("zed",), session_id=8)
    d.add("amy", seen)
    d.p("amy").done.discard(d.enc_id)                                          # 新島的這位村民還沒完成
    r = _text(d, "amy", ok=True)
    assert r["probe_available"] is False and not d.rec("amy").get("probe")


def test_protocol_text_route_general_room_result_has_no_probe_available():
    """回歸：一般房文字作答的 result 不帶 probe_available。"""
    from backend.game.expedition.game import ExpeditionGame
    g = ExpeditionGame(PACK, "amy", rng=random.Random(0), clock=Clock())
    g.add_player("amy")
    enc = next(e for e in g.world.encounters.values() if e.kind == "villager" and e.zone == 0)
    p = g.players["amy"]
    p.x, p.z = enc.x, enc.z + 1
    g.handle("amy", "EXP_INTERACT", ExpInteractPayload(encounter_id=enc.encounter_id))
    reply, _ = g.handle("amy", "EXP_ANSWER", ExpAnswerPayload(
        encounter_id=enc.encounter_id, answer=p.current["key"]["answer_card"]["content"], level=2))
    assert "probe_available" not in reply["result"]


def test_spec_exp_lab_3_1_controls_sun_carries_idle_limit_ms_from_lab_cfg():
    """SPEC-EXP-LAB §3.1、SPEC-PROTO EXP_LAB：lab.controls.sun.idle_limit_ms = lab_control_idle_s × 1000
    （讀 lab_cfg，非預設值也生效）。"""
    b = Box(("amy", "ben"))
    b.g.lab_cfg = {**b.g.lab_cfg, "lab_control_idle_s": 12.5}
    r = b.interact("amy", "group_lab")
    assert r["lab"]["controls"]["sun"]["idle_limit_ms"] == 12500
    b.lab("ben", "join", lab_id=b.lab_id("amy"))
    assert all(m["payload"]["lab"]["controls"]["sun"]["idle_limit_ms"] == 12500 for m in b.got("amy", "EXP_LAB"))


# ====================================================================== A：突變存活後補強（red first）

def test_ac_lab_01_only_bet_two_or_three_wrong_first_answers_enter_the_mistake_book():
    """AC-LAB-01、SPEC-EXP-LAB §2.3（沿用 game.py 錯題規則）：押 1 答錯不進錯題本；押 2 答錯進一筆。"""
    b = Box(("amy", "ben"))
    for u, level in (("amy", 1), ("ben", 2)):
        b.interact(u, "solo_lab")
        b.lab(u, "predict", choice_id="outside", level=level)
        b.noon(u)
    assert len(b.p("amy").mistakes) == 0 and len(b.p("ben").mistakes) == 1


def test_ac_lab_18_wrong_reveal_uses_the_reveal_wrong_template_and_right_uses_reveal_ok():
    """AC-LAB-18、SPEC-PACK §1.2：揭曉台詞依判定選範本（reveal_ok／reveal_wrong），各一句。"""
    act = next(a for _, a in PACK.activities() if a.item_id == "sa-p2-flagpole")
    tid = {ln.event: ln.template_id for ln in act.lines}
    b = Box(("amy", "ben"))
    for u, choice in (("amy", "outside"), ("ben", "inside")):
        b.interact(u, "solo_lab")
        b.lab(u, "predict", choice_id=choice, level=1)
    assert b.noon("amy")["result"]["line"]["template_id"] == tid["reveal_wrong"]
    assert b.noon("ben")["result"]["line"]["template_id"] == tid["reveal_ok"]


def test_l08_holder_is_the_earliest_online_locker_not_the_first_member():
    """SPEC-EXP-LAB L08：進 operate 時 holder = 最早鎖定且在線者（乙先鎖、甲後鎖 → 乙），不是第一位組員。"""
    b = Box(("amy", "ben"))
    b.interact("amy", "group_lab")
    b.lab("ben", "join", lab_id=b.lab_id("amy"))
    b.lab("amy", "start")
    b.lab("ben", "predict", choice_id="inside", level=1)
    r = b.lab("amy", "predict", choice_id="inside", level=1)
    assert r["lab"]["phase"] == "operate" and r["lab"]["controls"]["sun"]["holder"] == "ben"


def test_ac_lab_31_probe_is_lifetime_once_across_islands():
    """AC-LAB-31、§2.4（PM Q4）：每人每探針終身一次——換島（新場次）再完成同一重點，不再提供探針。"""
    b = Box(("amy",))
    b.interact("amy", "solo_lab")
    b.lab("amy", "predict", choice_id="inside", level=1)
    b.noon("amy")
    assert b.lab("amy", "evidence", item_id="sa-p2-ev", choice_ids=EV_OK)["private"].get("probe")
    st = b.p("amy").save()
    d = Box(("zed",), session_id=8)
    d.add("amy", st)
    d.interact("amy", "solo_lab")
    d.lab("amy", "predict", choice_id="inside", level=1)
    d.noon("amy")
    r = d.lab("amy", "evidence", item_id="sa-p2-ev", choice_ids=EV_OK)
    assert r["private"]["stage"] == "done" and not r["private"].get("probe") and not d.rec("amy").get("probe")


def _p30_in_predict(window=300.0):
    """甲乙同組在 predict（窗口拉長）；甲鎖定、離組、S1 正午（P30 +2），停在 S1 內。"""
    b = Box(("amy", "ben", "eve"))
    b.g.lab_cfg = {**b.g.lab_cfg, "lab_predict_window_s": window}
    b.interact("amy", "group_lab")
    l1 = b.lab_id("amy")
    b.lab("ben", "join", lab_id=l1)
    b.lab("amy", "start")
    b.lab("amy", "predict", choice_id="inside", level=2)
    b.leave("amy")
    b.interact("amy", None)
    assert b.noon("amy")["result"]["lights"] == 2
    return b, l1


def test_s2_5_gate_release_does_not_publish_a_hold_whose_owner_is_still_in_s1():
    """§2.5、收尾點 ②／④：原組離開 predict 時只發布已收尾（離開或逾時）的暫存貢獻；甲仍在 S1 → 不發布，
    之後甲離開才恰一則。"""
    b, l1 = _p30_in_predict()
    total = b.g.shared_total
    b.clear_sent()
    b.lab("ben", "predict", choice_id="inside", level=1)                       # 原組離開 predict → operate
    assert b.g.labs[l1].phase == "operate" and b.g.shared_total == total and not b.got("eve", "EXP_SHARED")
    b.leave("amy")
    assert [m["payload"]["total"] for m in b.got("eve", "EXP_SHARED")] == [total + 2]


def test_s2_5_hold_timeout_while_original_group_still_predicts_waits_for_the_gate():
    """§2.5、收尾點 ④＋發布閘門：P30 + lab_departed_hold_s 到期時原組仍在 predict（窗口 300 秒）→ 不推送；
    原組離開 predict 的同一步才恰一則 EXP_SHARED。"""
    b, l1 = _p30_in_predict()
    total = b.g.shared_total
    b.clear_sent()
    b.tick(b.g._cfg("lab_departed_hold_s") + 1)
    assert b.g.labs[l1].phase == "predict" and b.g.shared_total == total and not b.got("eve", "EXP_SHARED")
    b.lab("ben", "predict", choice_id="inside", level=1)
    assert [m["payload"]["total"] for m in b.got("eve", "EXP_SHARED")] == [total + 2]


def test_sync_s1_effect_applied_by_hold_timeout_pushes_exp_scene_effects():
    """SYNC §1：收尾點 ④（逾時發布、沒有其他場景訊息的那筆交易）第一次發布正貢獻 → 同一步推 EXP_SCENE.effects。"""
    from backend.tests.test_lab_continuation import _e
    b, l1 = _e()
    b.leave("amy")
    b.clock.advance(10)
    b.interact("amy", None)
    b.noon("amy")
    b.clear_sent()
    b.tick(b.g._cfg("lab_departed_hold_s") + 1)
    assert b.g.effects == [EFFECT] and b.got("ben", "EXP_SHARED")
    assert [m["payload"]["effects"] for m in b.got("ben", "EXP_SCENE")] == [[EFFECT]]
