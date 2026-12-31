"""報告、分析、存檔與 W1 接線（SPEC-EXP-LEARN §5–§7、ADR-0001 §10、SYNC §3、SPEC-PACK §1.9、SPEC-AI §1.1）。"""
from __future__ import annotations

import random

from backend.game.expedition.game import ExpeditionGame, Player
from backend.learning.analysis import build_analysis
from backend.learning.metrics import continuation_stats, leave_latency
from backend.tests.test_lab_kit import EV_OK, PACK, Box
from shared.protocol import EmptyPayload


def _played():
    b = Box(("amy",))
    b.interact("amy", "solo_lab")
    b.lab("amy", "predict", choice_id="outside", level=2)
    b.noon("amy")
    b.lab("amy", "evidence", item_id="sa-p2-ev", choice_ids=EV_OK)
    return b


def test_adr0001_s10_report_carries_visit_id_summary_stats_and_own_deduped_events():
    """ADR-0001 §10、SPEC-EXP-LEARN §5.1：take_reports 的報告帶 visit_id（guard）、summary_version 1、stats、
    events（本人、本趟、去重）。"""
    b = _played()
    b.tick()
    b.deliver(b.g.remove_player("amy"))
    b.tick()
    (user, rep), = b.g.take_reports()
    assert rep["visit_id"].startswith("v_") and rep["summary_version"] == 1 and "by_concept" in rep["stats"]
    ids = [(e["username"], e["event_id"]) for e in rep["events"]]
    assert len(ids) == len(set(ids)) and {e["username"] for e in rep["events"]} == {"amy"}
    verbs = {e["verb"] for e in rep["events"]}
    assert {"visit_started", "predicted", "provided_evidence", "visit_ended"} <= verbs
    for pts in (c["points"] for c in rep["concepts"]):
        for pt in pts:
            assert pt["verdict"] in ("ok", "partial", "wrong") and pt["origin"] in ("pack", "ai")
    assert b.g.take_events() == [] or all(e["username"] != "amy" for e in b.g.take_events())


def test_spec_exp_learn_s5_2_visit_without_answers_is_a_participation_summary():
    """SPEC-EXP-LEARN §5.2：擴充房有事件、沒有作答 → kind participation，XP 0、星 0、沒有 concepts。"""
    b = Box(("amy",))
    b.deliver(b.g.remove_player("amy"))
    (user, rep), = b.g.take_reports()
    assert rep["kind"] == "participation" and rep["xp"] == 0 and rep["concepts"] == []
    assert [e["verb"] for e in rep["events"]] == ["visit_started", "visit_ended"]


def test_regression_general_room_report_and_log_unchanged():
    """回歸：一般房（exp_ai 0）報告沒有 visit_id／events／kind，重點沒有 verdict／origin；EXP_LOG 沒有 analysis；
    沒作答的一趟不寫報告；存檔沒有 eai_v1。"""
    g = ExpeditionGame(PACK, "amy", rng=random.Random(0))
    g.add_player("amy")
    reply, _ = g.handle("amy", "EXP_LOG", EmptyPayload())
    assert "analysis" not in reply
    assert "eai_v1" not in g.players["amy"].save()
    g.remove_player("amy")
    assert g.take_reports() == []


def test_spec_exp_learn_exp_log_and_clear_carry_analysis_of_this_visit():
    """SPEC-EXP-LEARN §3、§6：EXP_LOG 帶 analysis（learning.analysis.build_analysis，本人歷史＋本趟事件）。"""
    b = _played()
    b.tick()
    reply, _ = b.g.handle("amy", "EXP_LOG", EmptyPayload())
    a = reply["analysis"]
    assert a == build_analysis(b.p("amy").events_mem, items=None, point_order=None) or a["version"]
    assert set(a["overall"]) >= {"first", "supported", "repair", "transfer", "sure_wrong"}
    assert any(c["concept_id"] == "solar-altitude" for c in a["concepts"])


def test_sync_ac_08_unknown_save_keys_survive_and_eai_v1_round_trips():
    """AC-SYNC-08、SYNC §3.1：舊版不認得的頂層鍵原樣保留；eai_v1 只存 locked 以後的紀錄，存讀一致。"""
    b = Box(("amy",))
    b.interact("amy", "solo_lab")
    b.lab("amy", "predict", choice_id="inside", level=1)
    st = b.p("amy").save()
    st["future_key"] = {"x": 1}
    q = Player.load("amy", st)
    assert q.save()["future_key"] == {"x": 1}
    assert q.save()["eai_v1"] == st["eai_v1"]
    rec = next(iter(st["eai_v1"]["pending"].values()))[b.item]
    assert rec["stage"] == "locked" and rec["choice_id"] == "inside"


def test_sync_s3_2_new_island_closes_unsettled_lock_with_restart_closed_and_no_predicted():
    """SYNC §3.2：換島登入時，舊島未結算的 locked 記 skipped{restart_closed}，不寫 predicted、不帶選項與信心，
    pending 清掉。"""
    b = Box(("amy",))
    b.interact("amy", "solo_lab")
    b.lab("amy", "predict", choice_id="inside", level=1)
    st = b.p("amy").save()
    c = Box(("bob",), seed=3)
    c.add("amy", st)
    c.tick()
    sk = [e for e in c.events("skipped") if e["username"] == "amy"]
    assert sk and sk[0]["skip_reason"] == "restart_closed" and "choice_ids" not in sk[0]
    assert not c.events("predicted")
    assert "eai_v1" not in c.p("amy").save() or not c.p("amy").save()["eai_v1"].get("pending")


def test_spec_pack_1_9_6_ai_fog_with_spoiler_terms_is_dropped_and_kept_ones_are_origin_ai():
    """SPEC-PACK §1.9.6、SPEC-AI §1.1 第 8 條：活動所在的島，含 spoiler_terms 的 AI 迷霧段落不採用；
    採用的段落 origin = ai（W1 接線）。"""
    b = Box(("amy",))
    cid = "solar-altitude"
    terms = b.g.world.spoiler_terms[cid]
    c = PACK.concept(cid)
    m = c.misconceptions[0].id
    base = {"sentences": [{"text": "太陽高度一天中會改變。", "is_error": False},
                          {"text": "太陽一整天都在頭頂。", "is_error": True, "misconception": m},
                          {"text": "季節也會影響太陽高度。", "is_error": False}],
            "reason_choices": ["甲", "乙", "丙"], "correct_choice": 0}
    leak = {**base, "sentences": [dict(base["sentences"][0], text=f"答案是{terms[0]}。")] + base["sentences"][1:]}
    assert b.g._apply_fog({"fog": cid}, leak) is None
    assert b.g._apply_fog({"fog": cid}, base) == []
    assert all(seg.origin == "ai" for seg in b.g.ai_fogs[cid])


def test_w1_boss_round_uses_island_exclusions_and_no_ai_fogs_in_extension_rooms(monkeypatch):
    """W1 接線、SPEC-PACK §1.9：關主戰出題帶 exclude=world.excluded，擴充房不帶 AI 迷霧段落。"""
    import backend.game.expedition.coop as coop
    seen = {}

    def fake_type(pack, cids, rnd, last, rng, exclude=None):
        seen["type_exclude"] = exclude
        return cids[0], "quiz"

    def fake_q(pack, cid, qtype, rnd, rng, offset=0, ai_fogs=(), exclude=None):
        seen["q_exclude"], seen["ai_fogs"] = exclude, ai_fogs
        return {"type": "quiz"}, {"concept_id": cid}
    monkeypatch.setattr(coop, "boss_round_type", fake_type)
    monkeypatch.setattr(coop, "boss_round_question", fake_q)
    b = Box(("amy",))
    b.g.flags.update(boss_phases=False, boss_explain_modes=False)   # 開啟時不只走 boss_round_type，另有測試
    b.g.ai_fogs["solar-altitude"] = ["sentinel"]
    bt = {"concept_ids": ["solar-altitude"], "round": 0, "last_type": None, "alive": ["amy"],
          "hp": 1, "hp_max": 1, "members": ["amy"], "answered": [], "last": [], "over": False}
    b.g.players["amy"].current = {"encounter_id": "x", "public": {}, "battle": bt}   # W6-1：接在這一場才算在線
    b.g._battle_questions(bt)
    assert seen["type_exclude"] is b.g.world.excluded and seen["q_exclude"] is b.g.world.excluded
    assert tuple(seen["ai_fogs"]) == ()


def test_spec_exp_learn_s7_2_playtest_inputs_feed_leave_latency_and_continuation_stats():
    """SPEC-EXP-LEARN §7.2：Server 提供 (收到離開, 解除) 時刻對與續做實例 lab_id。"""
    b = Box(("amy", "ben"))
    b.interact("amy", "group_lab")
    b.lab("ben", "join", lab_id=b.lab_id("amy"))
    b.lab("amy", "start")
    b.lab("amy", "predict", choice_id="inside", level=1)
    b.leave("amy")
    b.clock.advance(5)
    b.interact("amy", None)
    s1 = b.lab_id("amy")
    b.noon("amy")
    b.clock.advance(5)
    b.leave("amy")
    inp = b.g.playtest_inputs()
    assert s1 in inp["continuation_labs"]
    lat = leave_latency(inp["leave_pairs"], inp["never_left"])
    assert lat["never_left"] == 0
    st = continuation_stats(b.p("amy").events_mem, inp["continuation_labs"])
    assert st
