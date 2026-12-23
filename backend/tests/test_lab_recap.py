"""W5 G10：回顧（AC-JNY-08；SPEC-JOURNEY §4「回顧不能創造沒做過的事」；SPEC-AI §8.6；w4-rulings W5-7）。

EXP_LOG／EXP_CLEAR 帶 recap：規則句、事實逐項對應本人本趟事件；同趟第一次展示後凍結。exp_recap 結果
只有「已展示、合法、本人畫面仍開著」才採用（記 port.recap_used）；遲到、越權、改數字、跨人都不換畫面。
固定分組由 Hub 給（learning_ctx 的 ai_group，鍵名暫定），lab-engine 只讀。
"""
from __future__ import annotations

from backend.game.expedition import port
from backend.tests.test_lab_port_card import _box, _leave
from backend.tests.test_lab_relanding import _solo_run
from shared.protocol import EmptyPayload

TPL = {"recap.success": "你自己完成了「{what}」。"}


def _log(b, user):
    reply, _ = b.g.handle(user, "EXP_LOG", EmptyPayload())
    return reply


def _good(b, user, fact_id, **kw):
    return {"fact_id": fact_id, "template_id": "recap.success", "slots": {"what": "影子比較"},
            "user": user, "visit_id": b.p(user).visit_id, **kw}


def test_ac_jny_08_recap_facts_map_to_own_events_only():
    b = _solo_run(True)
    rec = _log(b, "amy")["recap"]
    own = {e["event_id"] for e in b.p("amy").events_mem}
    assert rec["source"] == "rule" and rec["facts"]
    assert all(f["fact_id"] in own for f in rec["facts"])
    ben = _log(b, "ben")["recap"]
    assert ben["facts"] == []                                  # 乙沒做過 → 不創造事實


def test_w5_18_shown_facts_are_kept_and_new_kinds_appended():
    """W5-18：已展示的事實保留 fact_id、順序與文字；同種類的新事實不換；新種類接在後面，合計 ≤ 3。"""
    b = _solo_run(True)
    r1 = _log(b, "amy")["recap"]
    p = b.p("amy")
    p.events_mem.append({"event_id": "x:predicted:99", "verb": "predicted", "verdict": "ok",
                         "concept_id": "solar-altitude", "point_id": "p2"})
    p.events_mem.insert(0, {"event_id": "x:predicted:0", "verb": "predicted", "verdict": "ok",
                            "concept_id": "solar-altitude", "point_id": "p1"})
    r2 = _log(b, "amy")["recap"]
    assert r2["facts"][:len(r1["facts"])] == r1["facts"] and len(r2["facts"]) <= 3


def test_w5_18_empty_recap_never_freezes():
    b = _box({})
    assert _log(b, "amy")["recap"] == {"facts": [], "source": "rule"}
    b.p("amy").events_mem.append({"event_id": f"{b.p('amy').visit_id}:predicted:1", "verb": "predicted",
                                  "verdict": "ok", "concept_id": "solar-altitude", "point_id": "p2"})
    r = _log(b, "amy")["recap"]
    assert [f["fact_id"] for f in r["facts"]] == [f"{b.p('amy').visit_id}:predicted:1"]


def test_w5_18_wrong_first_then_fixed_is_a_repair_not_a_success():
    """W5-18：答錯後才做對的是修正，不誇「自己完成」；有協助的做對也不算 success。"""
    from backend.game.expedition.port import rule_recap
    from backend.tests.test_lab_kit import PACK
    ev = [{"event_id": "v:predicted:1", "verb": "predicted", "verdict": "wrong", "concept_id": "solar-altitude",
           "point_id": "p2"},
          {"event_id": "v:provided_evidence:2", "verb": "provided_evidence", "verdict": "ok",
           "concept_id": "solar-altitude", "point_id": "p2"}]
    assert [(f["kind"], f["fact_id"]) for f in rule_recap(None, ev, PACK)["facts"]] == [
        ("repair", "v:provided_evidence:2")]
    helped = [{"event_id": "v:predicted:3", "verb": "predicted", "verdict": "ok", "assistance": ["hint"],
               "concept_id": "solar-altitude", "point_id": "p2"}]
    assert rule_recap(None, helped, PACK)["facts"] == []


def test_ac_jny_08_only_shown_and_valid_result_is_adopted_once():
    b = _solo_run(True)
    assert b.g.port_recap_result("amy", _good(b, "amy", "nope"), TPL)["reject_reason"] == "late"   # 未展示
    rec = _log(b, "amy")["recap"]
    fid = rec["facts"][0]["fact_id"]
    res = b.g.port_recap_result("amy", _good(b, "amy", fid), TPL)
    assert res["adopted"] is True and res["recap"]["source"] == "ai"
    assert res["recap"]["facts"][0]["text"] == "你自己完成了「影子比較」。"
    assert b.p("amy").eai["port"]["recap_used"] == [fid]
    assert _log(b, "amy")["recap"] == res["recap"]
    again = b.g.port_recap_result("amy", _good(b, "amy", fid), TPL)
    assert (again["adopted"], again["reject_reason"]) == (False, "once_per_visit")


def test_ac_jny_08_invalid_results_do_not_change_the_screen():
    b = _solo_run(True)
    rec = _log(b, "amy")["recap"]
    fid = rec["facts"][0]["fact_id"]
    cases = {
        "unknown_fact": _good(b, "amy", "other:predicted:1"),
        "cross_user": {**_good(b, "amy", fid), "user": "ben"},
        "bad_template": {**_good(b, "amy", fid), "template_id": "recap.free_text"},
        "changed_numbers": {**_good(b, "amy", fid), "slots": {"what": "3 次"}},
    }
    for why, result in cases.items():
        r = b.g.port_recap_result("amy", result, TPL)
        assert (r["adopted"], r["reject_reason"], r["recap"]) == (False, why, rec), why
    assert port.adopt_recap(rec, None, user="amy", visit_id=b.p("amy").visit_id, shown_open=True,
                            templates=TPL) == (rec, "timeout")
    assert port.adopt_recap(rec, cases["unknown_fact"], user="amy", visit_id=b.p("amy").visit_id,
                            shown_open=False, templates=TPL) == (rec, "late")
    assert port.port_state(b.p("amy").eai)["recap_used"] == []
    assert _log(b, "amy")["recap"] == rec


def test_ac_jny_08_late_result_after_leaving_is_dropped():
    b = _solo_run(True)
    rec = _log(b, "amy")["recap"]
    good = _good(b, "amy", rec["facts"][0]["fact_id"])
    save = _leave(b, "amy")
    r = b.g.port_recap_result("amy", good, TPL)
    assert (r["adopted"], r["reject_reason"]) == (False, "late")
    assert save["eai_v1"]["port"]["recap_used"] == []


def test_w5_7_fixed_group_is_read_from_hub_context_control_is_rule_only():
    b = _solo_run(True)
    b.g.learning_ctx["amy"]["ai_group"] = "control"
    rec = _log(b, "amy")["recap"]
    r = b.g.port_recap_result("amy", _good(b, "amy", rec["facts"][0]["fact_id"]), TPL)
    assert (r["adopted"], r["reject_reason"]) == (False, "control_group")
    assert b.g.recap_group("amy") == "control" and b.g.recap_group("ben") is None


def test_w5_8_no_recap_with_flag_off_or_in_general_rooms():
    b = _solo_run(False)
    assert "recap" not in _log(b, "amy")
    b2 = _box({})
    b2.g.exp_ai = 0
    assert "recap" not in _log(b2, "amy")


# ---------------------------------------------------------------------- W5-19：真實的修正、下一步

def test_w5_19_all_correct_gives_only_success_no_invented_repair():
    from backend.game.expedition.port import rule_recap
    from backend.tests.test_lab_kit import PACK
    ev = [{"event_id": "v:predicted:1", "verb": "predicted", "verdict": "ok", "concept_id": "solar-altitude",
           "point_id": "p2"},
          {"event_id": "v:provided_evidence:2", "verb": "provided_evidence", "verdict": "ok",
           "concept_id": "solar-altitude", "point_id": "p2"},
          {"event_id": "v:variant:3", "verb": "variant", "verdict": "ok", "concept_id": "solar-altitude",
           "point_id": "p2"}]
    facts = rule_recap(None, ev, PACK)["facts"]
    assert [f["kind"] for f in facts] == ["success"] and all("修正" not in f["text"] for f in facts)


def test_w5_19_wrong_evidence_then_correct_variant_is_a_repair():
    """W5-19：先答錯的不只預測，證據或變式答錯／部分對也算。"""
    from backend.game.expedition.port import rule_recap
    from backend.tests.test_lab_kit import PACK
    ev = [{"event_id": "v:predicted:1", "verb": "predicted", "verdict": "ok", "concept_id": "solar-altitude",
           "point_id": "p2"},
          {"event_id": "v:provided_evidence:2", "verb": "provided_evidence", "verdict": "partial",
           "concept_id": "solar-altitude", "point_id": "p2"},
          {"event_id": "v:variant:3", "verb": "variant", "verdict": "ok", "concept_id": "solar-altitude",
           "point_id": "p2"}]
    assert [(f["kind"], f["fact_id"]) for f in rule_recap(None, ev, PACK)["facts"]] == [
        ("success", "v:predicted:1"), ("repair", "v:variant:3")]


def _clear_recap(b, user="amy"):
    outs = b.g._clear(b.p(user))
    return outs[0].message["payload"].get("recap")


def test_w5_19_next_fact_only_on_exp_clear_and_matches_the_port_card():
    b = _solo_run(True)                                          # 下一步：SA p2 try_yourself
    visit = b.p("amy").visit_id
    assert "next" not in [f["kind"] for f in _log(b, "amy")["recap"]["facts"]]
    rec = _clear_recap(b)
    nxt = [f for f in rec["facts"] if f["kind"] == "next"]
    assert len(nxt) == 1 and nxt[0]["fact_id"] == f"{visit}:next:next.try_yourself"
    assert rec["facts"][-1] is not None and rec["facts"][-1]["kind"] == "next" and len(rec["facts"]) <= 3
    assert "next" not in [f["kind"] for f in _log(b, "amy")["recap"]["facts"]]   # EXP_LOG 永遠不帶
    assert _clear_recap(b) == rec                                # 再送一次 EXP_CLEAR：同一份
    card = _leave(b, "amy")["eai_v1"]["port"]["card"]
    assert (card["template_id"], card["text"]) == ("next.try_yourself", nxt[0]["text"])   # 與回港卡一致


def test_w5_19_no_next_without_success_or_repair_or_without_a_next_step():
    b = _box({"solar-altitude": ("next.try_yourself", "p2")})   # 沒做事：沒有成功／修正 → 沒有下一步句
    assert _clear_recap(b) == {"facts": [], "source": "rule"}
    b2 = _solo_run(True, nexts={})                               # 有成功、沒有下一步 → 不加
    assert "next" not in [f["kind"] for f in _clear_recap(b2)["facts"]]


def test_w5_19_flag_off_clear_is_unchanged():
    b = _solo_run(False)
    assert _clear_recap(b) is None


def test_w5_19_next_fact_never_reaches_the_ai_request():
    """build_request 只收找得到本人事件的事實：next 不送，也不會單獨觸發呼叫。"""
    from backend.ai import recap as ai_recap
    b = _solo_run(True)
    rec = _clear_recap(b)
    req = ai_recap.build_request(rec, list(b.p("amy").events_mem), b.g.pack, user="amy",
                                 visit_id=b.p("amy").visit_id)
    nid = next(f["fact_id"] for f in rec["facts"] if f["kind"] == "next")
    assert req is not None and nid not in req.fact_map.values()
    only = {"source": "rule", "facts": [f for f in rec["facts"] if f["kind"] == "next"]}
    assert ai_recap.build_request(only, list(b.p("amy").events_mem), b.g.pack, user="amy",
                                  visit_id=b.p("amy").visit_id) is None
