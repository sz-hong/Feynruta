"""W4 整合裁定 I-8、I-6、I-3 的學習端（docs/plans/w4-rulings.md §4）。

I-8：SPEC-EVENT followup_kind 新增 observe（PM-8 只描述觀察的追問）。
I-6：continue_solo 沿用 left_reason=leave；續做與離開指標照 leave 計。
I-3：草稿的 peer 只記在下一次查證／講解步驟列的 assistance；不回寫已鎖定的獨立預測、不新增動詞。"""
from __future__ import annotations

import pytest

from backend.learning.events import EventError, readable, validate_event
from backend.learning.metrics import continuation_stats, personal_metrics
from backend.tests.learning_builders import Visit, at, att, lab


# ---------------------------------------------------------------- I-8

def _followup(kind):
    v = Visit("amy", 1)
    return v.add("followup_offered", 10, encounter_id="e2", concept_id="c1", point_id="p1", asker="apprentice",
                 followup_kind=kind, followup_outcome="answered")


@pytest.mark.parametrize("kind", ["original", "counterexample", "causal_link", "new_condition", "observe"])
def test_i8_followup_kind_accepts_observe(kind):
    validate_event(_followup(kind))


def test_i8_unknown_followup_kind_still_rejected():
    with pytest.raises(EventError):
        validate_event(_followup("observe_more"))


def test_i8_observe_followup_is_readable_and_not_assessed():
    v = Visit("amy", 1)
    v.predicted(5, 1, "ok", 2)
    v.add("followup_offered", 10, encounter_id="e2", concept_id="c1", point_id="p1", asker="villager",
          followup_kind="observe", followup_outcome="skipped")
    assert readable(v.events)[1] == 0
    m = personal_metrics(v.events)
    assert (m["first"]["num"], m["first"]["den"]) == (1, 1)


# ---------------------------------------------------------------- I-6

def _continue_solo(v: Visit, t, group_lab, solo_lab, encounter_id="e1"):
    """lab.py _lab_continue_solo：同一筆交易、同一時刻寫下離組（leave，帶原組 lab_id）與續做實例進入。"""
    v.add("encounter_left", t, encounter_id=encounter_id, left_reason="leave", lab_id=group_lab)
    v.add("encounter_entered", t, encounter_id=encounter_id, path="solo_lab", resume=True, lab_id=solo_lab)


def test_i6_continue_solo_leave_counts_in_continuation_stats():
    amy = Visit("amy", 1)
    amy.add("encounter_entered", 5, encounter_id="e1", path="group_lab", resume=False, lab_id=lab(1))
    _continue_solo(amy, 20, lab(1), lab(2))
    amy.add("revealed", 40, encounter_id="e1", lab_id=lab(2), covers_item_ids=["i1"], revealed_as="locked")
    amy.add("encounter_left", 50, encounter_id="e1", left_reason="leave", lab_id=lab(2))
    for e in amy.events:
        validate_event(e)
    r = continuation_stats(amy.events, continuation_labs={lab(2)})
    assert r["total"] == {"n": 1, "median": 30.0, "p90": 30.0}
    assert r["reveal_to_wrap"] == {"n": 1, "median": 10.0, "p90": 10.0}
    assert r["interrupted"] == 0


def test_i6_continue_solo_then_disconnect_with_grace_is_interrupted():
    amy = Visit("amy", 1)
    _continue_solo(amy, 20, lab(1), lab(2))
    amy.add("encounter_left", 30, encounter_id="e1", left_reason="disconnect", lab_id=lab(2))
    amy.add("visit_ended", 200, end_reason="grace_expired")
    r = continuation_stats(amy.events, continuation_labs={lab(2)})
    assert r["total"]["n"] == 0 and r["interrupted"] == 1


# ---------------------------------------------------------------- I-3

def test_i3_draft_peer_sits_on_next_step_row_and_never_rewrites_locked_prediction():
    v = Visit("amy", 1)
    v.predicted(10, 1, "ok", 2, group_size=2)                       # 已鎖定的獨立預測
    v.add("peer_result_seen", 20, encounter_id="e1", lab_id=lab(1), covers_item_ids=["i1"])                                              # 展開草稿
    ev = v.evidence(30, 2, 1, "ok", "done")                          # 下一次提交的查證步驟列
    ev["assistance"] = ["peer"]
    for e in v.events:
        validate_event(e)
    assert {e["verb"] for e in v.events} <= {"visit_started", "predicted", "peer_result_seen", "provided_evidence"}
    assert readable(v.events)[1] == 0
    m = personal_metrics(v.events)
    assert (m["first"]["num"], m["first"]["den"]) == (1, 1)          # 首答仍算獨立
    assert m["supported"]["den"] == 0 and m["supported"]["sources"] == {}
    assert v.events[1]["assistance"] == []                           # 已鎖定的預測沒有被回寫
    assert validate_event(ev)["assistance"] == ["peer"]
