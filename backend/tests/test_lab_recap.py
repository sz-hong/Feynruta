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


def test_ac_jny_08_recap_is_frozen_once_shown_in_the_visit():
    b = _solo_run(True)
    r1 = _log(b, "amy")["recap"]
    b.p("amy").events_mem.append({"event_id": "x:predicted:99", "verb": "predicted", "verdict": "ok",
                                  "concept_id": "solar-altitude", "point_id": "p2"})
    assert _log(b, "amy")["recap"] == r1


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
